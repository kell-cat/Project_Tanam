import json

from fastapi import Depends, HTTPException, Form
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from main import app, get_db, find, save, ADMIN, CREATIVE, BASE_DIR, Disease, ArAsset, Order
from mobile import MobileOrder

WEB_DIR = BASE_DIR / "web"
WEB_DIR.mkdir(exist_ok=True)


@app.put("/api/admin/diseases/{disease_id}", dependencies=ADMIN)
def edit_disease(disease_id: int, plant_name: str = Form(...), disease_name: str = Form(...),
                 description: str = Form(...), db: Session = Depends(get_db)):
    d = find(db, Disease, disease_id, "Penyakit")
    d.plant_name, d.disease_name, d.description = plant_name, disease_name, description
    return save(db, d)


@app.delete("/api/admin/diseases/{disease_id}", dependencies=ADMIN)
def delete_disease(disease_id: int, db: Session = Depends(get_db)):
    d = find(db, Disease, disease_id, "Penyakit")
    try:
        db.delete(d)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "Penyakit masih punya obat atau aset AR, hapus itu dulu")
    return {"message": "Penyakit dihapus"}


@app.get("/api/creative/diseases", dependencies=CREATIVE)
def creative_diseases(db: Session = Depends(get_db)):
    return db.query(Disease).all()


@app.delete("/api/creative/assets/{asset_id}", dependencies=CREATIVE)
def delete_asset(asset_id: int, db: Session = Depends(get_db)):
    db.delete(find(db, ArAsset, asset_id, "Aset"))
    db.commit()
    return {"message": "Aset dihapus"}


@app.get("/api/web/orders", dependencies=ADMIN)
def web_orders(db: Session = Depends(get_db)):
    result, used = [], set()
    for m in db.query(MobileOrder).order_by(MobileOrder.id.desc()):
        ids = json.loads(m.order_ids)
        used.update(ids)
        rows = db.query(Order).filter(Order.id.in_(ids)).all()
        result.append({
            "id": m.nomor, "ids": ids, "pembeli": rows[0].farmer_name if rows else "-",
            "alamat": m.alamat_snapshot, "metode": m.metode_pembayaran,
            "status": rows[0].status if rows else "-", "total": m.total,
            "items": [{"produk_id": i["produk_kode"], "jumlah": i["jumlah"]} for i in json.loads(m.items)],
        })
    for o in db.query(Order).order_by(Order.id.desc()):
        if o.id not in used:
            result.append({"id": f"AR-{o.id}", "ids": [o.id], "pembeli": o.farmer_name, "alamat": "-",
                           "metode": "-", "status": o.status, "total": o.total_price,
                           "items": [{"produk_id": str(o.product_id), "jumlah": o.total_quantity}]})
    return result


app.mount("/web", StaticFiles(directory=WEB_DIR, html=True), name="web")