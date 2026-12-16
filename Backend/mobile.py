import base64, hashlib, hmac, json, os, time, uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Header
from pydantic import BaseModel, Field
from sqlalchemy import Column, Integer, String, Text, Float
from sqlalchemy.orm import Session
from PIL import Image, ImageOps

from main import Base, engine, get_db, sign, model, Disease, Product, Order

ONGKIR = 12000
router = APIRouter()


class User(Base):
    __tablename__ = "mobile_users"
    id = Column(Integer, primary_key=True)
    nama = Column(String(100))
    email = Column(String(150), unique=True)
    password_hash = Column(String(200))


class Address(Base):
    __tablename__ = "mobile_addresses"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, index=True)
    nama_penerima = Column(String(100))
    telepon = Column(String(30))
    alamat_lengkap = Column(Text)
    utama = Column(Integer, default=0)


class Cart(Base):
    __tablename__ = "mobile_cart"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, index=True)
    product_id = Column(Integer)
    jumlah = Column(Integer)


class MobileOrder(Base):
    __tablename__ = "mobile_orders"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, index=True)
    nomor = Column(String(40))
    dibuat_pada = Column(String(30))
    metode_pembayaran = Column(String(30))
    alamat_snapshot = Column(Text)
    total = Column(Float)
    items = Column(Text)
    order_ids = Column(Text)


Base.metadata.create_all(bind=engine)


class RegisterBody(BaseModel):
    nama: str = Field(min_length=1)
    email: str
    password: str = Field(min_length=6)


class LoginBody(BaseModel):
    email: str
    password: str


class AddressBody(BaseModel):
    nama_penerima: str
    telepon: str
    alamat_lengkap: str
    utama: bool = False


class CartBody(BaseModel):
    produk_kode: str = ""
    jumlah: int = Field(1, ge=1)


class OrderBody(BaseModel):
    alamat_id: int
    metode_pembayaran: str


def hash_password(password: str, salt: bytes = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 210000)
    return f"{salt.hex()}${digest.hex()}"


def make_token(user_id: int) -> str:
    data = base64.urlsafe_b64encode(f"u|{user_id}|{int(time.time()) + 2592000}".encode()).decode()
    return f"{data}.{sign(data)}"


def current_user(authorization: str = Header(None), db: Session = Depends(get_db)) -> User:
    try:
        data, signature = authorization.removeprefix("Bearer ").split(".")
        if not hmac.compare_digest(signature, sign(data)):
            raise ValueError
        kind, user_id, expires = base64.urlsafe_b64decode(data).decode().split("|")
        if kind != "u" or int(expires) < time.time():
            raise ValueError
    except (ValueError, AttributeError):
        raise HTTPException(401, "Silakan login terlebih dahulu")
    user = db.get(User, int(user_id))
    if not user:
        raise HTTPException(401, "Akun tidak ditemukan")
    return user


def auth_reply(user: User):
    return {"success": True, "token": make_token(user.id),
            "user": {"id": user.id, "nama": user.nama, "email": user.email}}


@router.post("/auth/register", status_code=201)
def register(body: RegisterBody, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(400, "Email sudah terdaftar")
    user = User(nama=body.nama.strip(), email=email, password_hash=hash_password(body.password))
    db.add(user)
    db.commit()
    return auth_reply(user)


@router.post("/auth/login")
def login(body: LoginBody, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == body.email.strip().lower()).first()
    if user:
        salt = bytes.fromhex(user.password_hash.split("$")[0])
        if hmac.compare_digest(hash_password(body.password, salt), user.password_hash):
            return auth_reply(user)
    raise HTTPException(401, "Email atau password salah")


def product_dict(p: Product):
    return {"kode": str(p.id), "nama": p.name, "kategori": (p.category or "").strip().title(),
            "deskripsi": p.label_dose or "", "harga": int(p.price), "harga_promo": None, "stok": p.stock}


@router.get("/products")
def products(db: Session = Depends(get_db)):
    return {"success": True, "products": [product_dict(p) for p in db.query(Product).all()]}


@router.post("/predict")
def predict(plant: str = Form(...), image: UploadFile = File(...), db: Session = Depends(get_db)):
    try:
        picture = ImageOps.exif_transpose(Image.open(image.file)).convert("RGB")
    except Exception:
        raise HTTPException(400, "File bukan gambar yang valid")
    plant = plant.lower().strip()
    result = model.predict(picture, conf=0.25)[0]
    found = [(float(b.conf), result.names[int(b.cls)]) for b in result.boxes]
    found = [f for f in found if f[1].startswith(plant + "_")]
    confidence, label = max(found, default=(0, ""))
    disease = db.query(Disease).filter(Disease.ai_label == label).first()
    medicines = [p for p in disease.products if p.verified == 1] if disease else []
    return {
        "success": True, "plant": plant, "predicted_class": label,
        "disease_name": disease.disease_name if disease else "Belum yakin, coba foto ulang",
        "symptoms": disease.description if disease else "-",
        "description": disease.description if disease else "-",
        "handling": [], "confidence": round(confidence * 100, 2),
        "recommended_products": [product_dict(p) for p in medicines],
    }


def own_address(db, user, address_id):
    a = db.get(Address, address_id)
    if not a or a.user_id != user.id:
        raise HTTPException(404, "Alamat tidak ditemukan")
    return a


@router.get("/addresses")
def addresses(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(Address).filter(Address.user_id == user.id).order_by(Address.utama.desc(), Address.id.desc())
    return {"success": True, "addresses": rows.all()}


@router.post("/addresses", status_code=201)
def add_address(body: AddressBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = Address(user_id=user.id, **body.model_dump())
    db.add(a)
    db.commit()
    return {"success": True, "address_id": a.id}


@router.put("/addresses/{address_id}")
def edit_address(address_id: int, body: AddressBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = own_address(db, user, address_id)
    for key, value in body.model_dump().items():
        setattr(a, key, value)
    db.commit()
    return {"success": True}


@router.delete("/addresses/{address_id}")
def delete_address(address_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(own_address(db, user, address_id))
    db.commit()
    return {"success": True}


def cart_rows(db, user):
    return db.query(Cart).filter(Cart.user_id == user.id)


def set_cart(db, user, code: str, qty: int, add: bool):
    product = db.get(Product, int(code)) if code.isdigit() else None
    if not product:
        raise HTTPException(404, "Produk tidak ditemukan")
    row = cart_rows(db, user).filter(Cart.product_id == product.id).first()
    total = qty + (row.jumlah if row and add else 0)
    if total > (product.stock or 0):
        raise HTTPException(400, "Stok tidak cukup")
    if not row:
        row = Cart(user_id=user.id, product_id=product.id)
        db.add(row)
    row.jumlah = total
    db.commit()
    return {"success": True}


@router.get("/cart")
def get_cart(user: User = Depends(current_user), db: Session = Depends(get_db)):
    items = [{**product_dict(db.get(Product, c.product_id)), "jumlah": c.jumlah}
             for c in cart_rows(db, user) if db.get(Product, c.product_id)]
    subtotal = sum(i["harga"] * i["jumlah"] for i in items)
    ongkir = ONGKIR if items else 0
    return {"success": True, "items": items, "subtotal": subtotal, "ongkir": ongkir, "total": subtotal + ongkir}


@router.post("/cart/items")
def add_cart(body: CartBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return set_cart(db, user, body.produk_kode, body.jumlah, True)


@router.put("/cart/items/{code}")
def edit_cart(code: str, body: CartBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return set_cart(db, user, code, body.jumlah, False)


@router.delete("/cart/items/{code}")
def remove_cart(code: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    cart_rows(db, user).filter(Cart.product_id == code).delete()
    db.commit()
    return {"success": True}


@router.post("/orders", status_code=201)
def checkout(body: OrderBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    address = own_address(db, user, body.alamat_id)
    cart = cart_rows(db, user).all()
    if not cart:
        raise HTTPException(400, "Keranjang kosong")
    items, rows, subtotal = [], [], 0
    for c in cart:
        p = db.get(Product, c.product_id)
        updated = db.query(Product).filter(Product.id == c.product_id, Product.stock >= c.jumlah).update(
            {Product.stock: Product.stock - c.jumlah})
        if not p or not updated:
            db.rollback()
            raise HTTPException(400, "Stok tidak cukup")
        price = int(p.price)
        subtotal += price * c.jumlah
        items.append({"produk_kode": str(p.id), "nama_produk": p.name, "jumlah": c.jumlah, "harga_satuan": price})
        row = Order(farmer_name=user.nama, land_area_hectare=0, product_id=p.id,
                    total_quantity=c.jumlah, total_price=price * c.jumlah)
        db.add(row)
        rows.append(row)
    db.flush()
    order = MobileOrder(
        user_id=user.id, nomor=f"TS-{uuid.uuid4().hex[:8].upper()}",
        dibuat_pada=datetime.now().isoformat(timespec="seconds"),
        metode_pembayaran=body.metode_pembayaran,
        alamat_snapshot=f"{address.nama_penerima}, {address.telepon}, {address.alamat_lengkap}",
        total=subtotal + ONGKIR, items=json.dumps(items), order_ids=json.dumps([r.id for r in rows]))
    db.add(order)
    cart_rows(db, user).delete()
    db.commit()
    return {"success": True, "order_id": order.id, "nomor": order.nomor,
            "status": "Menunggu Konfirmasi", "total": order.total}


@router.get("/orders")
def orders(user: User = Depends(current_user), db: Session = Depends(get_db)):
    output = []
    for o in db.query(MobileOrder).filter(MobileOrder.user_id == user.id).order_by(MobileOrder.id.desc()):
        first = db.get(Order, json.loads(o.order_ids)[0])
        output.append({"nomor": o.nomor, "dibuat_pada": o.dibuat_pada, "total": o.total,
                       "status": first.status if first else "Diproses", "items": json.loads(o.items),
                       "metode_pembayaran": o.metode_pembayaran, "alamat_snapshot": o.alamat_snapshot})
    return {"success": True, "total": len(output), "orders": output}