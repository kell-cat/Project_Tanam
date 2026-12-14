from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, Column, Integer, String, Text, Float, ForeignKey
from sqlalchemy.orm import sessionmaker, declarative_base, Session, relationship
from ultralytics import YOLO
from PIL import Image, ImageOps
import os, shutil

# Model AI
model = YOLO(os.path.join(os.path.dirname(os.path.abspath(__file__)), "best.pt"))

# 1. Koneksi ke Database MySQL XAMPP (db_tanaman_ar)
DATABASE_URL = "mysql+pymysql://root:@127.0.0.1:3306/db_tanaman_ar"
engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# 2. Definisi Tabel Database
class Disease(Base):
    __tablename__ = "diseases"
    id = Column(Integer, primary_key=True, index=True)
    plant_name = Column(String(50))
    ai_label = Column(String(100), unique=True, index=True)
    disease_name = Column(String(100))
    description = Column(Text)
    products = relationship("Product", back_populates="disease")

class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True, index=True)
    disease_id = Column(Integer, ForeignKey("diseases.id"))
    name = Column(String(100))
    category = Column(String(50))
    price = Column(Float)
    stock = Column(Integer)
    dose_per_hectare = Column(Float)
    unit = Column(String(20))
    image_url = Column(String(255), nullable=True)
    verified = Column(Integer, default=0)
    reg_number = Column(String(50))
    label_dose = Column(String(100))
    source = Column(String(255))
    disease = relationship("Disease", back_populates="products")

class ArAsset(Base):
    __tablename__ = "ar_assets"
    id = Column(Integer, primary_key=True, index=True)
    disease_id = Column(Integer, ForeignKey("diseases.id"))
    title = Column(String(100))
    asset_type = Column(String(50))  # Gambar Panduan / Model 3D
    file_url = Column(String(255))

class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True, index=True)
    farmer_name = Column(String(100))
    land_area_hectare = Column(Float)
    product_id = Column(Integer, ForeignKey("products.id"))
    total_quantity = Column(Float)
    total_price = Column(Float)
    status = Column(String(50), default="Menunggu Konfirmasi")

Base.metadata.create_all(bind=engine)

# 3. Inisialisasi Aplikasi FastAPI
app = FastAPI(title="API Sistem Deteksi Penyakit & Obat Tanaman")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

os.makedirs("uploads", exist_ok=True)
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# ==========================================
# A. ENDPOINT AUTENTIKASI (WEB DASHBOARD)
# ==========================================
@app.post("/api/login")
def login(username: str = Form(...), password: str = Form(...)):
    # Akun bawaan untuk Admin dan Tim Kreatif
    if username == "admin" and password == "admin123":
        return {"status": "success", "role": "admin", "name": "Administrator"}
    elif username == "kreatif" and password == "kreatif123":
        return {"status": "success", "role": "kreatif", "name": "Tim Kreatif AR"}
    raise HTTPException(status_code=401, detail="Username atau password salah")

# ==========================================
# B. ENDPOINT UNTUK APLIKASI UNITY (PETANI)
# ==========================================
@app.get("/api/scan-result/{ai_label}")
def get_scan_result(ai_label: str, land_area: float = 1.0, db: Session = Depends(get_db)):
    disease = db.query(Disease).filter(Disease.ai_label == ai_label).first()
    if not disease:
        raise HTTPException(status_code=404, detail="Label penyakit belum terdaftar di database")

    recommendations = []
    # Hanya obat yang sudah diverifikasi yang ditampilkan
    for p in [x for x in disease.products if x.verified == 1]:
        needed_qty = round(p.dose_per_hectare * land_area, 2)
        recommendations.append({
            "product_id": p.id,
            "name": p.name,
            "category": p.category,
            "price_per_unit": p.price,
            "unit": p.unit,
            "recommended_quantity": needed_qty,
            "estimated_total_price": round(needed_qty * p.price, 2),
            "image_url": p.image_url,
            "reg_number": p.reg_number,
            "label_dose": p.label_dose
        })

    assets = db.query(ArAsset).filter(ArAsset.disease_id == disease.id).all()

    return {
        "disease_id": disease.id,
        "plant": disease.plant_name,
        "disease_name": disease.disease_name,
        "description": disease.description,
        "land_area_hectare": land_area,
        "recommended_medicines": recommendations,
        "ar_assets": assets
    }

@app.post("/api/orders")
def create_order(farmer_name: str, product_id: int, land_area: float, db: Session = Depends(get_db)):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Produk obat tidak ditemukan")
    if product.verified != 1:
        raise HTTPException(status_code=400, detail="Obat ini belum diverifikasi")

    qty = round(product.dose_per_hectare * land_area, 2)
    total = round(qty * product.price, 2)

    new_order = Order(
        farmer_name=farmer_name,
        land_area_hectare=land_area,
        product_id=product_id,
        total_quantity=qty,
        total_price=total
    )
    db.add(new_order)
    db.commit()
    db.refresh(new_order)
    return {"message": "Pesanan berhasil dibuat", "order": new_order}

# ==========================================
# C. ENDPOINT UNTUK WEB ADMIN (PENYAKIT & OBAT)
# ==========================================
@app.get("/api/admin/diseases")
def get_all_diseases(db: Session = Depends(get_db)):
    return db.query(Disease).all()

@app.post("/api/admin/diseases")
def add_disease(plant_name: str = Form(...), ai_label: str = Form(...), disease_name: str = Form(...), description: str = Form(...), db: Session = Depends(get_db)):
    disease = Disease(plant_name=plant_name, ai_label=ai_label, disease_name=disease_name, description=description)
    db.add(disease)
    db.commit()
    db.refresh(disease)
    return disease

@app.get("/api/admin/products")
def get_all_products(db: Session = Depends(get_db)):
    return db.query(Product).all()

@app.post("/api/admin/products")
def add_product(
    disease_id: int = Form(...),
    name: str = Form(...),
    category: str = Form(...),
    price: float = Form(...),
    stock: int = Form(...),
    dose_per_hectare: float = Form(...),
    unit: str = Form(...),
    file: UploadFile = File(None),
    db: Session = Depends(get_db)
):
    file_path = None
    if file and file.filename:
        file_path = f"uploads/{file.filename}"
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

    product = Product(
        disease_id=disease_id, name=name, category=category,
        price=price, stock=stock, dose_per_hectare=dose_per_hectare,
        unit=unit, image_url=file_path
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return product

@app.put("/api/admin/products/{product_id}")
def update_product(
    product_id: int,
    name: str = Form(...),
    category: str = Form(...),
    price: float = Form(...),
    stock: int = Form(...),
    dose_per_hectare: float = Form(...),
    unit: str = Form(...),
    db: Session = Depends(get_db)
):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Obat tidak ditemukan")
    product.name = name
    product.category = category
    product.price = price
    product.stock = stock
    product.dose_per_hectare = dose_per_hectare
    product.unit = unit
    db.commit()
    db.refresh(product)
    return product

@app.put("/api/admin/products/{product_id}/verify")
def verify_product(
    product_id: int,
    reg_number: str = Form(...),
    label_dose: str = Form(...),
    source: str = Form(...),
    verified: int = Form(1),
    db: Session = Depends(get_db)
):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Obat tidak ditemukan")
    product.reg_number = reg_number
    product.label_dose = label_dose
    product.source = source
    product.verified = verified
    db.commit()
    db.refresh(product)
    return product

@app.delete("/api/admin/products/{product_id}")
def delete_product(product_id: int, db: Session = Depends(get_db)):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Obat tidak ditemukan")
    db.delete(product)
    db.commit()
    return {"message": "Obat berhasil dihapus"}

# ==========================================
# D. ENDPOINT PESANAN & TIM KREATIF AR
# ==========================================
@app.get("/api/admin/orders")
def get_all_orders(db: Session = Depends(get_db)):
    return db.query(Order).all()

@app.put("/api/admin/orders/{order_id}/status")
def update_order_status(order_id: int, status: str = Form(...), db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Pesanan tidak ditemukan")
    order.status = status
    db.commit()
    return {"message": "Status pesanan diperbarui", "order": order}

@app.get("/api/creative/assets")
def get_all_assets(db: Session = Depends(get_db)):
    return db.query(ArAsset).all()

@app.post("/api/creative/assets")
def upload_ar_asset(
    disease_id: int = Form(...),
    title: str = Form(...),
    asset_type: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    file_path = f"uploads/{file.filename}"
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    asset = ArAsset(disease_id=disease_id, title=title, asset_type=asset_type, file_url=file_path)
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return asset

# ==========================================
# E. ENDPOINT DETEKSI AI
# ==========================================
@app.post("/api/detect")
def detect(file: UploadFile = File(...), land_area: float = 1.0, db: Session = Depends(get_db)):
    try:
        image = ImageOps.exif_transpose(Image.open(file.file)).convert("RGB")
    except Exception:
        raise HTTPException(status_code=400, detail="File bukan gambar yang valid")

    result = model.predict(image, conf=0.25)[0]
    detections = [
        {
            "ai_label": result.names[int(b.cls)],
            "confidence": round(float(b.conf), 2),
            "box": [round(x) for x in b.xyxy[0].tolist()],
        }
        for b in result.boxes
    ]

    best = max(detections, key=lambda d: d["confidence"], default=None)
    if not best or best["confidence"] < 0.5:
        return {"confident": False, "message": "Belum yakin, coba foto ulang",
                "detections": detections, "info": None}

    info = None
    if db.query(Disease).filter(Disease.ai_label == best["ai_label"]).first():
        info = get_scan_result(best["ai_label"], land_area, db)

    return {"confident": True, "message": "Terdeteksi",
            "detections": detections, "info": info}