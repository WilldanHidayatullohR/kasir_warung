from datetime import datetime
import io
import json
import math
from pathlib import Path
import struct
import wave
import pandas as pd
from PIL import Image
import streamlit as st

try:
    from pyzbar.pyzbar import decode as decode_barcodes

    PYZBAR_AVAILABLE = True
    PYZBAR_ERROR = ""
except Exception as exc:
    decode_barcodes = None
    PYZBAR_AVAILABLE = False
    PYZBAR_ERROR = str(exc)

st.set_page_config(
    page_title="Kasir Warung",
    layout="wide",
)

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)
INVENTORY_FILE = DATA_DIR / "inventory.json"
TX_FILE = DATA_DIR / "transactions.json"

DEFAULT_INVENTORY = []


def load_json(path: Path, default):
    if not path.exists():
        path.write_text(json.dumps(default, indent=2, ensure_ascii=False), encoding="utf-8")
        return json.loads(json.dumps(default))
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return json.loads(json.dumps(default))


def save_json(path: Path, payload):
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def format_rp(amount: int | float) -> str:
    return f"Rp {int(round(amount)):,}".replace(",", ".")


def make_beep_wav(freq: float = 1050.0, duration_sec: float = 0.14, sample_rate: int = 22050) -> bytes:
    buf = io.BytesIO()
    n_samples = int(sample_rate * duration_sec)
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        for i in range(n_samples):
            env = math.sin(math.pi * (i / max(1, n_samples - 1)))
            sample = int(0.45 * 32767 * env * math.sin(2 * math.pi * freq * i / sample_rate))
            wav_file.writeframesraw(struct.pack("<h", sample))
    return buf.getvalue()


BEEP_WAV_BYTES = make_beep_wav()


def decode_barcode_image(image_stream) -> list[str]:
    if not PYZBAR_AVAILABLE or decode_barcodes is None or image_stream is None:
        return []
    try:
        img = Image.open(image_stream).convert("RGB")
        results = decode_barcodes(img)
        codes: list[str] = []
        for r in results:
            val = r.data.decode("utf-8", errors="ignore").strip()
            if val and val not in codes:
                codes.append(val)
        return codes
    except Exception:
        return []


def build_receipt_text(tx: dict) -> str:
    lines = [
        "========================================",
        "           STRUK KASIR WARUNG           ",
        "========================================",
        f"No. Nota : {tx['id']}",
        f"Waktu    : {tx['timestamp']}",
        "----------------------------------------",
    ]
    for item in tx["items"]:
        sub = item["qty"] * item["price"]
        lines.append(f"{item['name']} ({item['sku']})")
        lines.append(f"  {item['qty']} x {format_rp(item['price'])} = {format_rp(sub)}")
    lines.extend([
        "----------------------------------------",
        f"Total Item  : {tx['total_qty']} pcs",
        f"Subtotal    : {format_rp(tx['subtotal'])}",
        f"Diskon      : -{format_rp(tx['discount'])}",
        f"Total Bayar : {format_rp(tx['total'])}",
        f"Tunai       : {format_rp(tx['cash'])}",
        f"Kembalian   : {format_rp(tx['change'])}",
        "========================================",
        "     Terima kasih sudah berbelanja.     ",
        "========================================",
    ])
    return "\n".join(lines)


if "inventory" not in st.session_state:
    st.session_state.inventory = load_json(INVENTORY_FILE, DEFAULT_INVENTORY)

if "transactions" not in st.session_state:
    st.session_state.transactions = load_json(TX_FILE, [])

if "cart" not in st.session_state:
    st.session_state.cart = {}

if "last_receipt" not in st.session_state:
    st.session_state.last_receipt = ""

if "beep_trigger" not in st.session_state:
    st.session_state.beep_trigger = 0

if "last_cam_digest" not in st.session_state:
    st.session_state.last_cam_digest = None


def add_to_cart(sku: str, add_qty: int = 1, play_beep: bool = False) -> bool:
    item = next((x for x in st.session_state.inventory if x["sku"] == sku), None)
    if not item:
        st.toast(f"SKU '{sku}' tidak ditemukan.")
        return False

    current_qty = st.session_state.cart.get(sku, 0)
    next_qty = current_qty + add_qty

    if item["stock"] <= 0:
        st.toast(f"Stok '{item['name']}' habis.")
        return False

    if next_qty > item["stock"]:
        st.toast(f"Stok '{item['name']}' tersisa {item['stock']} pcs.")
        next_qty = item["stock"]

    st.session_state.cart[sku] = next_qty
    st.toast(f"{item['name']} (x{next_qty}) masuk keranjang.")
    if play_beep:
        st.session_state.beep_trigger += 1
    return True


inv_df = pd.DataFrame(st.session_state.inventory)
low_stock_count = int((inv_df["stock"] <= 5).sum()) if not inv_df.empty and "stock" in inv_df.columns else 0
today_str = datetime.now().strftime("%Y-%m-%d")
today_tx = [t for t in st.session_state.transactions if t["timestamp"].startswith(today_str)]
today_sales = sum(t["total"] for t in today_tx)
today_profit = sum(t.get("profit", 0) for t in today_tx)

st.title("Kasir Warung")

if st.session_state.beep_trigger > 0:
    st.audio(BEEP_WAV_BYTES, format="audio/wav", autoplay=True)

m1, m2, m3, m4 = st.columns(4)
m1.metric("Omzet Hari Ini", format_rp(today_sales))
m2.metric("Estimasi Laba Hari Ini", format_rp(today_profit))
m3.metric("Jenis Barang", len(st.session_state.inventory))
m4.metric("Stok Menipis (<= 5)", low_stock_count)

tab_kasir, tab_stok, tab_riwayat = st.tabs(["Kasir", "Stok Barang", "Riwayat Struk"])

with tab_kasir:
    col_katalog, col_keranjang = st.columns([1.35, 1], gap="large")

    with col_katalog:
        st.subheader("Cari / Scan Barang")
        with st.form("scan_form", clear_on_submit=True):
            c_scan, c_qty, c_btn = st.columns([2.5, 1, 1])
            scan_code = c_scan.text_input(
                "SKU atau Nama Barang",
                placeholder="SKU atau nama barang",
                label_visibility="collapsed",
            )
            scan_qty = c_qty.number_input("Qty", min_value=1, max_value=99, value=1, label_visibility="collapsed")
            submitted_scan = c_btn.form_submit_button("Tambah", use_container_width=True, type="primary")

        if submitted_scan and scan_code.strip():
            needle = scan_code.strip().lower()
            matched = next(
                (
                    x
                    for x in st.session_state.inventory
                    if x["sku"].lower() == needle or needle in x["name"].lower()
                ),
                None,
            )
            if matched:
                add_to_cart(matched["sku"], int(scan_qty), play_beep=False)
                st.rerun()
            else:
                st.warning(f"'{scan_code}' tidak ditemukan.")

        with st.expander("Scan Kamera", expanded=False):
            if not PYZBAR_AVAILABLE:
                st.info("Kamera barcode (`pyzbar`) belum aktif di lingkungan ini. Gunakan input SKU atau daftar barang.")
                if PYZBAR_ERROR:
                    st.caption(PYZBAR_ERROR)
            else:
                cam_qty = st.number_input("Qty per Scan", min_value=1, max_value=99, value=1, key="cam_qty")
                cam_photo = st.camera_input("Ambil foto barcode/QR", key="pos_camera")
                if cam_photo is not None:
                    raw_bytes = cam_photo.getvalue()
                    digest = hash(raw_bytes)
                    if digest != st.session_state.last_cam_digest:
                        st.session_state.last_cam_digest = digest
                        codes = decode_barcode_image(io.BytesIO(raw_bytes))
                        if codes:
                            added = False
                            for code in codes:
                                matched = next(
                                    (x for x in st.session_state.inventory if x["sku"].lower() == code.lower()),
                                    None,
                                )
                                if matched:
                                    if add_to_cart(matched["sku"], int(cam_qty), play_beep=True):
                                        added = True
                                else:
                                    st.warning(f"Kode `{code}` tidak ada di stok.")
                            if added:
                                st.rerun()
                        else:
                            st.info("Barcode/QR tidak terbaca.")

        categories = ["Semua"] + sorted(
            {x.get("category", "Umum") for x in st.session_state.inventory if x.get("category")}
        )
        selected_cat = st.selectbox("Kategori", categories)

        filtered_items = [
            x
            for x in st.session_state.inventory
            if selected_cat == "Semua" or x.get("category") == selected_cat
        ]

        st.subheader("Daftar Barang")
        if not filtered_items:
            st.info("Belum ada barang.")
        else:
            for item in filtered_items:
                r1, r2, r3, r4 = st.columns([2.4, 1.2, 1, 1])
                with r1:
                    st.markdown(f"**{item['name']}**")
                    st.caption(f"`{item['sku']}` • {item.get('category', 'Umum')}")
                with r2:
                    st.markdown(f"**{format_rp(item['price'])}**")
                with r3:
                    stok_label = f"Stok: {item['stock']}"
                    if item["stock"] <= 0:
                        st.error("Habis")
                    elif item["stock"] <= 5:
                        st.warning(stok_label)
                    else:
                        st.caption(stok_label)
                with r4:
                    if st.button(
                        "Pilih",
                        key=f"pick_{item['sku']}",
                        disabled=item["stock"] <= 0,
                        use_container_width=True,
                    ):
                        add_to_cart(item["sku"], 1, play_beep=False)
                        st.rerun()
                st.divider()

    with col_keranjang:
        st.subheader("Keranjang")
        cart_rows = []
        subtotal = 0
        total_cost = 0
        total_qty = 0

        for sku, qty in list(st.session_state.cart.items()):
            item = next((x for x in st.session_state.inventory if x["sku"] == sku), None)
            if not item or qty <= 0:
                continue
            line_total = item["price"] * qty
            line_cost = item.get("cost", 0) * qty
            subtotal += line_total
            total_cost += line_cost
            total_qty += qty
            cart_rows.append((item, qty, line_total))

        if not cart_rows:
            st.info("Keranjang kosong.")
        else:
            for item, qty, line_total in cart_rows:
                c1, c2, c3, c4 = st.columns([2.2, 0.7, 0.7, 1.2])
                c1.markdown(
                    f"**{item['name']}**\n\n<small>{format_rp(item['price'])} / pcs</small>",
                    unsafe_allow_html=True,
                )
                if c2.button("-", key=f"dec_{item['sku']}"):
                    if qty <= 1:
                        st.session_state.cart.pop(item["sku"], None)
                    else:
                        st.session_state.cart[item["sku"]] = qty - 1
                    st.rerun()
                if c3.button("+", key=f"inc_{item['sku']}", disabled=qty >= item["stock"]):
                    st.session_state.cart[item["sku"]] = qty + 1
                    st.rerun()
                c4.markdown(f"**{qty}x**\n\n{format_rp(line_total)}")

            st.divider()
            discount = st.number_input("Diskon (Rp)", min_value=0, max_value=subtotal, value=0, step=1000)
            grand_total = max(0, subtotal - int(discount))
            est_profit = grand_total - total_cost

            st.markdown(f"### Total: **{format_rp(grand_total)}**")
            st.caption(f"Modal: {format_rp(total_cost)} • Laba: {format_rp(est_profit)}")

            if "cash_input" not in st.session_state or st.session_state.get("last_grand_total") != grand_total:
                st.session_state.cash_input = grand_total
                st.session_state.last_grand_total = grand_total

            p_cols = st.columns(4)
            if p_cols[0].button("Uang Pas", use_container_width=True):
                st.session_state.cash_input = grand_total
                st.rerun()
            for idx, denom in enumerate([20000, 50000, 100000], start=1):
                if p_cols[idx].button(format_rp(denom), use_container_width=True):
                    st.session_state.cash_input = max(grand_total, denom)
                    st.rerun()

            cash_paid = st.number_input(
                "Uang Tunai (Rp)",
                min_value=0,
                step=1000,
                key="cash_input",
            )
            change = int(cash_paid) - int(grand_total)

            if change < 0:
                st.error(f"Kurang {format_rp(abs(change))}")
            else:
                st.success(f"Kembalian: **{format_rp(change)}**")

            b1, b2 = st.columns(2)
            if b1.button("Kosongkan", use_container_width=True):
                st.session_state.cart = {}
                st.rerun()

            if b2.button("Bayar & Cetak Struk", type="primary", disabled=change < 0, use_container_width=True):
                sold_items = []
                for item, qty, _ in cart_rows:
                    item["stock"] = max(0, item["stock"] - qty)
                    sold_items.append(
                        {
                            "sku": item["sku"],
                            "name": item["name"],
                            "qty": qty,
                            "price": item["price"],
                            "cost": item.get("cost", 0),
                        }
                    )

                tx_record = {
                    "id": f"TRX-{datetime.now().strftime('%H%M%S')}",
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "items": sold_items,
                    "total_qty": total_qty,
                    "subtotal": subtotal,
                    "discount": int(discount),
                    "total": grand_total,
                    "cash": int(cash_paid),
                    "change": int(change),
                    "profit": int(est_profit),
                }

                st.session_state.transactions.insert(0, tx_record)
                st.session_state.cart = {}
                st.session_state.last_receipt = build_receipt_text(tx_record)

                save_json(INVENTORY_FILE, st.session_state.inventory)
                save_json(TX_FILE, st.session_state.transactions)
                st.success("Transaksi tersimpan.")
                st.rerun()

        if st.session_state.last_receipt:
            st.divider()
            st.subheader("Struk Terakhir")
            st.code(st.session_state.last_receipt, language="text")
            st.download_button(
                "Unduh Struk (.txt)",
                data=st.session_state.last_receipt,
                file_name=f"struk_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
                mime="text/plain",
                use_container_width=True,
            )

with tab_stok:
    col_form, col_table = st.columns([1, 1.5], gap="large")

    with col_form:
        st.subheader("Tambah / Edit Barang")
        with st.form("add_item_form", clear_on_submit=True):
            sku_in = st.text_input("SKU / Barcode")
            name_in = st.text_input("Nama Barang")
            cat_in = st.text_input("Kategori", value="Snack")
            price_in = st.number_input("Harga Jual (Rp)", min_value=500, value=5000, step=500)
            cost_in = st.number_input("Harga Modal (Rp)", min_value=0, value=3000, step=500)
            stock_in = st.number_input("Stok Awal", min_value=0, value=10, step=1)
            save_item = st.form_submit_button("Simpan Barang", type="primary", use_container_width=True)

        if save_item:
            clean_sku = sku_in.strip().upper()
            clean_name = name_in.strip()
            if not clean_sku or not clean_name:
                st.error("SKU dan nama barang wajib diisi.")
            else:
                existing = next((x for x in st.session_state.inventory if x["sku"].upper() == clean_sku), None)
                if existing:
                    existing["name"] = clean_name
                    existing["category"] = cat_in.strip() or "Umum"
                    existing["price"] = int(price_in)
                    existing["cost"] = int(cost_in)
                    existing["stock"] = int(stock_in)
                    st.success(f"Barang '{clean_sku}' diperbarui.")
                else:
                    st.session_state.inventory.append(
                        {
                            "sku": clean_sku,
                            "name": clean_name,
                            "category": cat_in.strip() or "Umum",
                            "price": int(price_in),
                            "cost": int(cost_in),
                            "stock": int(stock_in),
                        }
                    )
                    st.success(f"Barang '{clean_name}' ditambahkan.")
                save_json(INVENTORY_FILE, st.session_state.inventory)
                st.rerun()

        st.subheader("Restok")
        if st.session_state.inventory:
            sku_options = [f"{x['sku']} — {x['name']} (Stok: {x['stock']})" for x in st.session_state.inventory]
            picked_label = st.selectbox("Pilih Barang", sku_options)
            add_stock_val = st.number_input("Tambah Stok", min_value=1, max_value=500, value=10)
            if st.button("Update Stok", use_container_width=True):
                chosen_sku = picked_label.split(" — ")[0]
                target = next((x for x in st.session_state.inventory if x["sku"] == chosen_sku), None)
                if target:
                    target["stock"] += int(add_stock_val)
                    save_json(INVENTORY_FILE, st.session_state.inventory)
                    st.success(f"Stok {target['name']} menjadi {target['stock']} pcs.")
                    st.rerun()

    with col_table:
        st.subheader("Daftar Stok")
        if st.session_state.inventory:
            df_show = pd.DataFrame(st.session_state.inventory).rename(
                columns={
                    "sku": "SKU",
                    "name": "Nama Barang",
                    "category": "Kategori",
                    "price": "Harga Jual",
                    "cost": "Modal",
                    "stock": "Stok",
                }
            )
            st.dataframe(df_show, use_container_width=True, hide_index=True)
        else:
            st.info("Belum ada data barang.")

with tab_riwayat:
    st.subheader("Riwayat Transaksi")
    if not st.session_state.transactions:
        st.info("Belum ada transaksi.")
    else:
        tx_map = {
            f"{t['id']} | {t['timestamp']} | {format_rp(t['total'])}": t
            for t in st.session_state.transactions
        }
        selected_tx_key = st.selectbox("Pilih Transaksi", list(tx_map.keys()))
        selected_tx = tx_map[selected_tx_key]
        receipt_txt = build_receipt_text(selected_tx)

        st.code(receipt_txt, language="text")
        st.download_button(
            "Unduh Struk (.txt)",
            data=receipt_txt,
            file_name=f"{selected_tx['id'].lower()}.txt",
            mime="text/plain",
        )