import base64, hashlib, hmac, os, shutil, time, uuid
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, Column, Integer, String, Text, Float, ForeignKey
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker, declarative_base, Session, relationship
from ultralytics import YOLO
from PIL import Image, ImageOps

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

env_file = BASE_DIR / ".env"
if env_file.exists():
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())

SECRET_KEY = os.environ["SECRET_KEY"].encode()
USERS = {
    "admin": (os.environ["ADMIN_PASSWORD"], "admin", "Administrator"),
    "kreatif": (os.environ["KREATIF_PASSWORD"], "kreatif", "Tim Kreatif AR"),
}
DATABASE_URL = os.getenv("DATABASE_URL", "mysql+pymysql://root:@127.0.0.1:3306/db_tanaman_ar")

model = YOLO(str(BASE_DIR / "best.pt"))
model.predict(Image.new("RGB", (640, 640)), verbose=False)  # pemanasan

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class Disease(Base):
    __tablename__ = "diseases"
    id = Column(Integer, primary_key=True)
    plant_name = Column(String(50))
    ai_label = Column(String(100), unique=True)
    disease_name = Column(String(100))
    description = Column(Text)
    products = relationship("Product")


class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True)
    disease_id = Column(Integer, ForeignKey("diseases.id"))
    name = Column(String(100))
    category = Column(String(50))
    price = Column(Float)
    stock = Column(Integer)
    dose_per_hectare = Column(Float)
    unit = Column(String(20))
    image_url = Column(String(255))
    verified = Column(Integer, default=0)
    reg_number = Column(String(50))
    label_dose = Column(String(100))
    source = Column(String(255))


class ArAsset(Base):
    __tablename__ = "ar_assets"
    id = Column(Integer, primary_key=True)
    disease_id = Column(Integer, ForeignKey("diseases.id"))
    title = Column(String(100))
    asset_type = Column(String(50))
    file_url = Column(String(255))


class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)
    farmer_name = Column(String(100))
    land_area_hectare = Column(Float)
    product_id = Column(Integer, ForeignKey("products.id"))
    total_quantity = Column(Float)
    total_price = Column(Float)
    status = Column(String(50), default="Menunggu Konfirmasi")


Base.metadata.create_all(bind=engine)

app = FastAPI(title="API Sistem Deteksi Penyakit & Obat Tanaman")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def sign(data: str) -> str:
    return hmac.new(SECRET_KEY, data.encode(), hashlib.sha256).hexdigest()


def require(*roles):
    def check(cred: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
        try:
            data, signature = cred.credentials.split(".")
            if not hmac.compare_digest(signature, sign(data)):
                raise ValueError
            role, expires = base64.urlsafe_b64decode(data).decode().split("|")
            if int(expires) < time.time():
                raise ValueError
        except ValueError:
            raise HTTPException(401, "Sesi tidak valid, silakan login lagi")
        if role not in roles:
            raise HTTPException(403, "Tidak punya akses")
    return Depends(check)


ADMIN = [require("admin")]
CREATIVE = [require("admin", "kreatif")]


def find(db, table, item_id, label):
    item = db.get(table, item_id)
    if not item:
        raise HTTPException(404, f"{label} tidak ditemukan")
    return item


def save(db, item):
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "Data duplikat atau relasinya tidak valid")
    db.refresh(item)
    return item


def save_file(file: UploadFile, allowed: set) -> str:
    ext = Path(file.filename).suffix.lower()
    if ext not in allowed:
        raise HTTPException(400, f"Jenis file harus: {', '.join(sorted(allowed))}")
    name = uuid.uuid4().hex + ext
    with open(UPLOAD_DIR / name, "wb") as out:
        shutil.copyfileobj(file.file, out)
    return f"uploads/{name}"


IMAGES = {".jpg", ".jpeg", ".png", ".webp"}
ASSETS = IMAGES | {".mp4", ".glb"}


@app.post("/api/login")
def login(username: str = Form(...), password: str = Form(...)):
    user = USERS.get(username)
    if not user or not hmac.compare_digest(password.encode(), user[0].encode()):
        raise HTTPException(401, "Username atau password salah")
    data = base64.urlsafe_b64encode(f"{user[1]}|{int(time.time()) + 43200}".encode()).decode()
    return {"status": "success", "role": user[1], "name": user[2], "token": f"{data}.{sign(data)}"}


@app.get("/api/scan-result/{ai_label}")
def get_scan_result(ai_label: str, land_area: float = 1.0, db: Session = Depends(get_db)):
    disease = db.query(Disease).filter(Disease.ai_label == ai_label).first()
    if not disease:
        raise HTTPException(404, "Label penyakit belum terdaftar di database")
    medicines = []
    for p in disease.products:
        if p.verified != 1 or not p.dose_per_hectare:
            continue
        qty = round(p.dose_per_hectare * land_area, 2)
        medicines.append({
            "product_id": p.id, "name": p.name, "category": p.category,
            "price_per_unit": p.price, "unit": p.unit, "recommended_quantity": qty,
            "estimated_total_price": round(qty * p.price, 2), "image_url": p.image_url,
            "reg_number": p.reg_number, "label_dose": p.label_dose,
        })
    return {
        "disease_id": disease.id, "plant": disease.plant_name,
        "disease_name": disease.disease_name, "description": disease.description,
        "land_area_hectare": land_area, "recommended_medicines": medicines,
        "ar_assets": db.query(ArAsset).filter(ArAsset.disease_id == disease.id).all(),
    }


@app.post("/api/detect")
def detect(file: UploadFile = File(...), land_area: float = 1.0, db: Session = Depends(get_db)):
    try:
        image = ImageOps.exif_transpose(Image.open(file.file)).convert("RGB")
    except Exception:
        raise HTTPException(400, "File bukan gambar yang valid")
    result = model.predict(image, conf=0.25)[0]
    detections = [{
        "ai_label": result.names[int(b.cls)],
        "confidence": round(float(b.conf), 2),
        "box": [round(x) for x in b.xyxy[0].tolist()],
    } for b in result.boxes]
    best = max(detections, key=lambda d: d["confidence"], default=None)
    if not best or best["confidence"] < 0.5:
        return {"confident": False, "message": "Belum yakin, coba foto ulang",
                "detections": detections, "info": None}
    info = None
    if db.query(Disease).filter(Disease.ai_label == best["ai_label"]).first():
        info = get_scan_result(best["ai_label"], land_area, db)
    return {"confident": True, "message": "Terdeteksi", "detections": detections, "info": info}


@app.post("/api/orders")
def create_order(farmer_name: str, product_id: int, land_area: float, db: Session = Depends(get_db)):
    product = find(db, Product, product_id, "Obat")
    if product.verified != 1 or not product.dose_per_hectare:
        raise HTTPException(400, "Obat ini belum diverifikasi")
    if not 0 < land_area <= 1000:
        raise HTTPException(400, "Luas lahan tidak valid")
    qty = round(product.dose_per_hectare * land_area, 2)
    order = save(db, Order(farmer_name=farmer_name, land_area_hectare=land_area, product_id=product_id,
                           total_quantity=qty, total_price=round(qty * product.price, 2)))
    return {"message": "Pesanan berhasil dibuat", "order": order}


@app.get("/api/admin/diseases", dependencies=ADMIN)
def all_diseases(db: Session = Depends(get_db)):
    return db.query(Disease).all()


@app.post("/api/admin/diseases", dependencies=ADMIN)
def add_disease(plant_name: str = Form(...), ai_label: str = Form(...), disease_name: str = Form(...),
                description: str = Form(...), db: Session = Depends(get_db)):
    return save(db, Disease(plant_name=plant_name, ai_label=ai_label,
                            disease_name=disease_name, description=description))


@app.get("/api/admin/products", dependencies=ADMIN)
def all_products(db: Session = Depends(get_db)):
    return db.query(Product).all()


@app.post("/api/admin/products", dependencies=ADMIN)
def add_product(disease_id: int = Form(...), name: str = Form(...), category: str = Form(...),
                price: float = Form(...), stock: int = Form(...), dose_per_hectare: float = Form(...),
                unit: str = Form(...), file: UploadFile = File(None), db: Session = Depends(get_db)):
    image = save_file(file, IMAGES) if file and file.filename else None
    return save(db, Product(disease_id=disease_id, name=name, category=category, price=price,
                            stock=stock, dose_per_hectare=dose_per_hectare, unit=unit, image_url=image))


@app.put("/api/admin/products/{product_id}", dependencies=ADMIN)
def update_product(product_id: int, name: str = Form(...), category: str = Form(...),
                   price: float = Form(...), stock: int = Form(...), dose_per_hectare: float = Form(...),
                   unit: str = Form(...), db: Session = Depends(get_db)):
    p = find(db, Product, product_id, "Obat")
    p.name, p.category, p.price, p.stock = name, category, price, stock
    p.dose_per_hectare, p.unit = dose_per_hectare, unit
    return save(db, p)


@app.put("/api/admin/products/{product_id}/verify", dependencies=ADMIN)
def verify_product(product_id: int, reg_number: str = Form(...), label_dose: str = Form(...),
                   source: str = Form(...), verified: int = Form(1), db: Session = Depends(get_db)):
    p = find(db, Product, product_id, "Obat")
    if verified == 1 and not p.dose_per_hectare:
        raise HTTPException(400, "Isi dosis per hektare dulu")
    p.reg_number, p.label_dose, p.source, p.verified = reg_number, label_dose, source, verified
    return save(db, p)


@app.delete("/api/admin/products/{product_id}", dependencies=ADMIN)
def delete_product(product_id: int, db: Session = Depends(get_db)):
    p = find(db, Product, product_id, "Obat")
    try:
        db.delete(p)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "Obat sudah pernah dipesan, tidak bisa dihapus")
    return {"message": "Obat berhasil dihapus"}


@app.get("/api/admin/orders", dependencies=ADMIN)
def all_orders(db: Session = Depends(get_db)):
    return db.query(Order).all()


@app.put("/api/admin/orders/{order_id}/status", dependencies=ADMIN)
def update_order_status(order_id: int, status: str = Form(...), db: Session = Depends(get_db)):
    order = find(db, Order, order_id, "Pesanan")
    order.status = status
    return {"message": "Status pesanan diperbarui", "order": save(db, order)}


@app.get("/api/creative/assets", dependencies=CREATIVE)
def all_assets(db: Session = Depends(get_db)):
    return db.query(ArAsset).all()


@app.post("/api/creative/assets", dependencies=CREATIVE)
def upload_asset(disease_id: int = Form(...), title: str = Form(...), asset_type: str = Form(...),
                 file: UploadFile = File(...), db: Session = Depends(get_db)):
    return save(db, ArAsset(disease_id=disease_id, title=title, asset_type=asset_type,
                            file_url=save_file(file, ASSETS)))

from mobile import router
app.include_router(router)

from mobile import router
app.include_router(router)

import webapi