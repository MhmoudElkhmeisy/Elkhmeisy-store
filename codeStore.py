# -*- coding: utf-8 -*-
from flask import Flask, request, jsonify, render_template_string, redirect, url_for, session, send_file
import pymysql, json, traceback, os, io, csv
from datetime import datetime

# ================== إعدادات عامة ==================
app = Flask(__name__)

# سرّ الجلسة (غيّره في الإنتاج)
app.secret_key = os.getenv("SECRET_KEY", "khmeisy-sec-001")

# بيانات MySQL (عدّلها لو حابب أو استخدم متغيرات البيئة)
MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1")
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASS = os.getenv("MYSQL_PASS", "01008355343")  # غيّرها في الإنتاج
MYSQL_DB   = os.getenv("MYSQL_DB", "store_db")

# لوحة الإدارة
ADMIN_PASS = os.getenv("ADMIN_PASS", "admin123")

# شحن ثابت
SHIPPING_FEE = int(os.getenv("SHIPPING_FEE", "50"))  # 50 EGP

# واتساب (Twilio) — اختياري
# لو سيبتها فاضية، الكود يعمل DRY-RUN ويطبع في الـ console بدل ما يرسل فعليًا
TWILIO_SID    = os.getenv("TWILIO_SID", "")
TWILIO_TOKEN  = os.getenv("TWILIO_TOKEN", "")
WHATSAPP_FROM = os.getenv("WHATSAPP_FROM", "")                 # مثال: 'whatsapp:+14155238886'
WHATSAPP_TO   = os.getenv("WHATSAPP_TO", "whatsapp:+201005817493")  # رقم الإشعار بصيغة دولية

# ================== اتصال MySQL ==================
def mysql_conn(db=None):
    return pymysql.connect(
        host=MYSQL_HOST,
        user=MYSQL_USER,
        password=MYSQL_PASS,
        database=(db or MYSQL_DB),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
    )

def ensure_database():
    # إنشاء القاعدة لو مش موجودة
    conn = pymysql.connect(
        host=MYSQL_HOST, user=MYSQL_USER, password=MYSQL_PASS,
        charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor, autocommit=True
    )
    try:
        with conn.cursor() as c:
            c.execute(f"CREATE DATABASE IF NOT EXISTS `{MYSQL_DB}` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;")
    finally:
        conn.close()

def init_db():
    ensure_database()
    with mysql_conn() as conn:
        with conn.cursor() as c:
            # إنشاء الجدول بالسكيمة الكاملة
            c.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INT AUTO_INCREMENT PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                phone VARCHAR(50) NOT NULL,
                email VARCHAR(255),
                governorate VARCHAR(120) NOT NULL,
                address TEXT NOT NULL,
                notes TEXT,
                items_json JSON,
                subtotal INT NOT NULL DEFAULT 0,
                shipping_fee INT NOT NULL DEFAULT 0,
                total INT NOT NULL,
                status ENUM('Pending','Confirmed','Delivered','Canceled') DEFAULT 'Pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            # ترقية لو أعمدة ناقصة (لو الجدول كان قديم)
            c.execute("SHOW COLUMNS FROM orders;")
            cols = {row["Field"] for row in c.fetchall()}

            def ensure_col(name, ddl):
                if name not in cols:
                    c.execute(f"ALTER TABLE orders ADD COLUMN {ddl};")

            ensure_col("governorate",  "governorate VARCHAR(120) NOT NULL DEFAULT ''")
            ensure_col("shipping_fee", "shipping_fee INT NOT NULL DEFAULT 0")
            ensure_col("subtotal",     "subtotal INT NOT NULL DEFAULT 0")
            ensure_col("status",       "status ENUM('Pending','Confirmed','Delivered','Canceled') NOT NULL DEFAULT 'Pending'")

init_db()

# ================== واتساب (مع ديباج واضح) ==================
def send_whatsapp_message(text):
    """
    يرسل واتساب عبر Twilio لو المتغيرات موجودة. غير كده يعمل DRY-RUN ويطبع السبب.
    """
    try:
        print("[WHATSAPP] cfg:",
              "SID=" + ("OK" if TWILIO_SID else "MISS"),
              "FROM=" + (WHATSAPP_FROM or "MISS"),
              "TO=" + (WHATSAPP_TO or "MISS"))

        if not (TWILIO_SID and TWILIO_TOKEN and WHATSAPP_FROM and WHATSAPP_TO):
            print("[WHATSAPP][DRY-RUN] >>>", text)
            return {"ok": False, "dry_run": True, "reason": "Missing Twilio env vars"}

        from twilio.rest import Client
        client = Client(TWILIO_SID, TWILIO_TOKEN)
        msg = client.messages.create(body=text, from_=WHATSAPP_FROM, to=WHATSAPP_TO)
        print("[WHATSAPP] sent, SID:", msg.sid)
        return {"ok": True, "sid": msg.sid}

    except Exception as e:
        print("[WHATSAPP] failed:", e)
        return {"ok": False, "error": str(e)}

# ================== واجهة المتجر (Front) ==================
STORE_HTML = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Elkhmeisy Store</title>
<script src="https://cdn.tailwindcss.com"></script>
<style>
 body{font-family:'Segoe UI',Tahoma,Geneva,Verdana,sans-serif;background:linear-gradient(135deg,#eef2f7,#c9d6ff)}
 .card{transition:transform .25s, box-shadow .25s}
 .card:hover{transform:translateY(-6px);box-shadow:0 18px 35px rgba(0,0,0,.12)}
 .btn-grad{background:linear-gradient(135deg,#667eea,#764ba2)}
 .btn-grad:hover{background:linear-gradient(135deg,#5a67d8,#6b46c1)}
 .cart-item{display:flex;justify-content:space-between;align-items:center;gap:.75rem;background:#f9fafb;border:1px solid #eef2f7;border-radius:.75rem;padding:.6rem .8rem}
</style>
</head>
<body class="min-h-screen flex flex-col">
<header class="bg-white/90 backdrop-blur shadow py-4 px-6 sticky top-0 z-50 flex items-center justify-between">
  <div class="flex items-center gap-2">
    <span class="text-2xl">🛍️</span>
    <h1 class="text-2xl md:text-3xl font-extrabold text-gray-800">Elkhmeisy</h1>
  </div>
  <button id="cartBtn" class="btn-grad text-white px-4 py-2 rounded-lg">سلة التسوق (0)</button>
</header>

<main class="container mx-auto px-5 md:px-8 py-8 flex-grow">
  <section class="text-center mb-10">
    <h2 class="text-3xl md:text-4xl font-extrabold text-gray-800 mb-2">اختار لبسك الشيك للشغل</h2>
    <p class="text-gray-600 max-w-3xl mx-auto">جودة عالية وأسعار مناسبة — والدفع عند الاستلام داخل مصر.</p>
  </section>

  <section id="products" class="mb-14">
    <h3 class="text-2xl font-bold text-gray-800 mb-6">المنتجات</h3>
    <div id="grid" class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-6"></div>
  </section>

  <section id="cartSection" class="max-w-3xl mx-auto bg-white p-6 rounded-xl shadow">
    <h3 class="text-2xl font-bold text-gray-800 mb-4">سلة التسوق</h3>
    <div id="cartItems" class="mb-4"></div>

    <!-- بيانات العميل -->
    <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
      <input id="custName" type="text" placeholder="الاسم الكامل *" class="border rounded px-3 py-2">
      <input id="custPhone" type="tel" placeholder="رقم الهاتف *" class="border rounded px-3 py-2">
      <input id="custEmail" type="email" placeholder="البريد الإلكتروني (اختياري)" class="border rounded px-3 py-2 md:col-span-2">
      <input id="custGov" type="text" placeholder="المحافظة *" class="border rounded px-3 py-2 md:col-span-2">
      <textarea id="custAddress" rows="3" placeholder="العنوان بالتفصيل *" class="border rounded px-3 py-2 md:col-span-2"></textarea>
      <input id="custNotes" type="text" placeholder="ملاحظات الطلب (اختياري)" class="border rounded px-3 py-2 md:col-span-2">
    </div>

    <!-- تنويه زر الواتساب -->
    <p class="text-red-600 font-bold mt-3">⚠️ ضروري الضغط على زر إرسال عبر واتساب بعد حفظ الطلب</p>

    <div class="text-gray-700 mt-2">الشحن: <b id="ship">50</b> جنيه</div>
    <div class="cart-total text-lg font-bold my-2">الإجمالي: 0 جنيه</div>

    <!-- حفظ في النظام (DB) -->
    <button class="btn-grad w-full py-3 font-semibold rounded text-white" onclick="placeOrder()">تأكيد الطلب (الدفع عند الاستلام)</button>

    <!-- NEW: زر إرسال عبر واتساب -->
    <button id="waBtn" class="w-full mt-3 py-3 font-semibold rounded text-white" style="background:#25D366" onclick="openWhatsApp()">
      إرسال الطلب عبر واتساب
    </button>

    <p id="orderStatus" class="text-center mt-3 text-green-600 hidden">✅ تم إرسال الطلب وحُفظ في النظام</p>
    <p id="orderError" class="text-center mt-3 text-red-600 hidden"></p>
  </section>
</main>

<footer class="text-center text-gray-600 py-6">© 2025 Elkhmeisy — كل الحقوق محفوظة</footer>

<script>
// منتجات (عينات)
const PRODUCTS = [
 {id:1,  name:"بدلة رجالي كلاسيك", price:3200, img:"https://images.unsplash.com/photo-1520975922284-9e0ce8273a3c?q=80&w=900&auto=format&fit=crop"},
 {id:2,  name:"قميص قطني رجالي",  price:650,  img:"https://images.unsplash.com/photo-1491553895911-0055eca6402d?q=80&w=900&auto=format&fit=crop"},
 {id:3,  name:"بليزر رمادي",      price:1400, img:"https://images.unsplash.com/photo-1551024601-bec78aea704b?q=80&w=900&auto=format&fit=crop"},
 {id:4,  name:"بنطلون قماش رسمي", price:900,  img:"https://images.unsplash.com/photo-1520975741500-2f8b3c32d6cf?q=80&w=900&auto=format&fit=crop"},
 {id:5,  name:"بلوزة سيدات رسمية", price:950,  img:"https://images.unsplash.com/photo-1541099649105-f69ad21f3246?q=80&w=900&auto=format&fit=crop"},
 {id:6,  name:"تنورة رسمية",       price:780,  img:"https://images.unsplash.com/photo-1542060748-10c28b62716f?q=80&w=900&auto=format&fit=crop"},
 {id:7,  name:"جاكيت نسائي",       price:1100, img:"https://images.unsplash.com/photo-1526045612212-70caf35c14df?q=80&w=900&auto=format&fit=crop"},
 {id:8,  name:"طقم سيدات رسمي",     price:2600, img:"https://images.unsplash.com/photo-1495121605193-b116b5b09a62?q=80&w=900&auto=format&fit=crop"},
];

const grid = document.getElementById('grid');
function renderProducts(){
  grid.innerHTML = '';
  PRODUCTS.forEach(p=>{
    const card = document.createElement('div');
    card.className = 'card bg-white p-4 rounded-xl';
    card.innerHTML = `
      <img class="w-full h-56 object-cover rounded-lg mb-3" src="${p.img}" alt="${p.name}">
      <h4 class="font-semibold text-gray-800">${p.name}</h4>
      <p class="text-blue-600 font-bold mt-2">${p.price.toLocaleString()} جنيه</p>
      <button class="btn-grad text-white w-full mt-3 py-2 rounded-lg" onclick="addToCart(${p.id})">أضف للسلة</button>`;
    grid.appendChild(card);
  });
}
renderProducts();

// السلة
let cart = JSON.parse(localStorage.getItem('cart')||'[]');
let subtotal = 0;
const cartBtn = document.getElementById('cartBtn');
const SHIP = 50; document.getElementById('ship').textContent = SHIP;

function saveCart(){ localStorage.setItem('cart', JSON.stringify(cart)); }
function updateCartCounter(){
  const count = cart.reduce((s,i)=>s+i.quantity,0);
  if(cartBtn) cartBtn.textContent = `سلة التسوق (${count})`;
}
function addToCart(id){
  const p = PRODUCTS.find(x=>x.id===id);
  if(!p) return;
  const i = cart.findIndex(x=>x.id===id);
  if(i>-1) cart[i].quantity += 1; else cart.push({id:p.id, name:p.name, price:p.price, quantity:1});
  saveCart(); updateCart();
}
function removeItem(idx){ cart.splice(idx,1); saveCart(); updateCart(); }
function changeQty(i,d){ cart[i].quantity += d; if(cart[i].quantity<=0) cart.splice(i,1); saveCart(); updateCart(); }
function updateCart(){
  const wrap = document.getElementById('cartItems');
  wrap.innerHTML=''; subtotal=0;
  if(cart.length===0){
    wrap.innerHTML='<p class="text-gray-500">السلة فارغة.</p>';
    document.querySelector('.cart-total').textContent='الإجمالي: 0 جنيه';
    updateCartCounter(); return;
  }
  cart.forEach((item, idx)=>{
    const line=item.price*item.quantity; subtotal+=line;
    const div=document.createElement('div');
    div.className='cart-item';
    div.innerHTML=`
      <span class="text-sm md:text-base">${item.name} × ${item.quantity} — ${line.toLocaleString()} جنيه</span>
      <div class="flex items-center gap-2">
        <button class="px-2 rounded bg-gray-200" onclick="changeQty(${idx},-1)">−</button>
        <button class="px-2 rounded bg-gray-200" onclick="changeQty(${idx},1)">+</button>
        <button class="text-red-600" onclick="removeItem(${idx})">حذف</button>
      </div>`;
    wrap.appendChild(div);
  });
  const total = subtotal + SHIP;
  document.querySelector('.cart-total').textContent = `الإجمالي: ${total.toLocaleString()} جنيه (منها شحن ${SHIP} جنيه)`;
  updateCartCounter();
}
updateCart();

async function placeOrder(){
  const name=document.getElementById('custName').value.trim();
  const phone=document.getElementById('custPhone').value.trim();
  const email=document.getElementById('custEmail').value.trim();
  const governorate=document.getElementById('custGov').value.trim();
  const address=document.getElementById('custAddress').value.trim();
  const notes=document.getElementById('custNotes').value.trim();
  const ok=document.getElementById('orderStatus');
  const err=document.getElementById('orderError');
  ok.classList.add('hidden'); err.classList.add('hidden'); err.textContent='';

  if(!name || !phone || !governorate || !address){ err.textContent='رجاءً املأ الاسم والهاتف والمحافظة والعنوان.'; err.classList.remove('hidden'); return; }
  if(cart.length===0){ err.textContent='السلة فارغة. أضف منتجات أولاً.'; err.classList.remove('hidden'); return; }

  const payload={customer:{name,phone,email,governorate,address,notes}, items:cart, subtotal};
  try{
    const res=await fetch('/order',{method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    const data=await res.json();

    if(res.ok && data.ok){
      // لو السيرفر رجّع رابط الشكر → حوّل
      const url = (data.next) || (`/thanks?name=${encodeURIComponent(name)}&id=${encodeURIComponent(data.order_id)}`);
      window.location.href = url;
      return;
    }
    // فشل: نعرض السبب القادم من السيرفر
    throw new Error(data.error||'فشل حفظ الطلب/إرسال الواتساب');

  }catch(e){
    err.textContent='تعذر إتمام الطلب: '+e.message+' — من فضلك أعد المحاولة.';
    err.classList.remove('hidden');
  }
}

// NEW: إرسال الطلب عبر واتساب مباشرة (بدون اعتماد على Twilio)
function openWhatsApp(){
  const WA_TO = "201005817493"; // << غيّر الرقم لبتاعك (دولي بدون +)
  const name=document.getElementById('custName').value.trim();
  const phone=document.getElementById('custPhone').value.trim();
  const gov=document.getElementById('custGov').value.trim();
  const address=document.getElementById('custAddress').value.trim();
  if(!name||!phone||!gov||!address||cart.length===0){
    alert('املأ البيانات الأساسية وأضف منتج قبل الإرسال على واتساب');
    return;
  }
  let subtotal=0;
  const lines=cart.map(it=>{
    const line=it.price*it.quantity; subtotal+=line;
    return `- ${it.name} × ${it.quantity} = ${line}ج`;
  });
  const total=subtotal+SHIP;
  const msg=`طلب جديد
الاسم: ${name}
الهاتف: ${phone}
المحافظة: ${gov}
العنوان: ${address}
${lines.join('\n')}
الإجمالي: ${total}ج (منها شحن ${SHIP}ج)`;
  const url=`https://wa.me/${WA_TO}?text=${encodeURIComponent(msg)}`;
  window.open(url,'_blank');
}
</script>
</body></html>
"""

# ================== صفحة الشكر ==================
THANKS_HTML = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>شكرًا لطلبك</title>
<script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="min-h-screen bg-gradient-to-br from-indigo-50 to-violet-100 flex items-center justify-center p-6">
  <div class="bg-white shadow-xl rounded-2xl p-8 max-w-lg w-full text-center">
    <div class="text-5xl mb-4">🎉</div>
    <h1 class="text-2xl font-extrabold text-gray-800 mb-2">شكرًا يا {{ name }} على تعاملك معانا!</h1>
    <p class="text-gray-700 mb-1">تم استلام طلبك رقم <b>#{{ oid }}</b> بنجاح ✅</p>
    <p class="text-gray-600 mb-6">هيتم التواصل معاك لتأكيد الطلب خلال وقت قصير.</p>
    <a href="/" class="inline-block bg-indigo-600 text-white px-5 py-2 rounded-lg hover:bg-indigo-700">الرجوع للمتجر</a>
  </div>
</body>
</html>
"""

# ================== لوحة الإدارة ==================
LOGIN_HTML = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/><script src="https://cdn.tailwindcss.com"></script><title>تسجيل الدخول</title></head>
<body class="bg-gray-100 min-h-screen flex items-center justify-center">
<form method="post" class="bg-white p-6 rounded shadow w-full max-w-sm space-y-3">
  <h1 class="text-xl font-bold text-center mb-2">لوحة الإدارة</h1>
  <input name="password" type="password" placeholder="كلمة السر" class="border rounded w-full px-3 py-2" required>
  {% if error %}<p class="text-red-600 text-sm">{{ error }}</p>{% endif %}
  <button class="bg-blue-600 text-white w-full py-2 rounded">دخول</button>
</form></body></html>"""

ADMIN_HTML = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/><script src="https://cdn.tailwindcss.com"></script><title>لوحة الإدارة</title></head>
<body class="bg-gray-100 min-h-screen">
<nav class="bg-white shadow px-4 py-3 flex justify-between items-center">
  <h1 class="text-xl font-bold">لوحة الإدارة</h1>
  <div class="flex items-center gap-2">
    <a href="/" class="text-blue-600">المتجر</a>
    <a href="{{ url_for('admin_export') }}" class="bg-green-600 text-white px-3 py-1 rounded">تصدير CSV</a>
    <a href="{{ url_for('admin_logout') }}" class="bg-gray-700 text-white px-3 py-1 rounded">خروج</a>
  </div>
</nav>
<main class="container mx-auto p-4">
<section class="bg-white rounded shadow p-4">
  <div class="flex flex-col md:flex-row md:items-end gap-3 mb-4">
    <input id="q" placeholder="بحث بالاسم/الهاتف" class="border rounded px-3 py-2 flex-1">
    <select id="status" class="border rounded px-3 py-2">
      <option value="">كل الحالات</option>
      <option>Pending</option><option>Confirmed</option><option>Delivered</option><option>Canceled</option>
    </select>
    <button onclick="loadOrders()" class="bg-blue-600 text-white px-4 py-2 rounded">تحديث</button>
  </div>
  <div class="overflow-auto">
    <table class="min-w-full text-sm">
      <thead><tr class="bg-gray-50"><th class="p-2">#</th><th class="p-2">العميل</th><th class="p-2">هاتف</th><th class="p-2">الإجمالي</th><th class="p-2">الحالة</th><th class="p-2">تاريخ</th><th class="p-2">إجراءات</th></tr></thead>
      <tbody id="rows"></tbody>
    </table>
  </div>
</section></main>

<div id="modal" class="hidden fixed inset-0 bg-black/50 flex items-center justify-center">
  <div class="bg-white rounded shadow-lg max-w-2xl w-full p-4">
    <div class="flex justify-between items-center mb-2">
      <h3 class="font-bold">تفاصيل الطلب</h3>
      <button onclick="toggleModal()" class="text-red-600">إغلاق</button>
    </div>
    <pre id="modalBody" class="text-sm bg-gray-50 p-3 rounded overflow-auto max-h-[60vh]"></pre>
  </div>
</div>

<script>
function toggleModal(content){ const m=document.getElementById('modal'); if(content){ document.getElementById('modalBody').textContent=content; } m.classList.toggle('hidden'); }
async function loadOrders(){
  const q=document.getElementById('q').value.trim();
  const st=document.getElementById('status').value;
  const res=await fetch('/admin/api/orders?q='+encodeURIComponent(q)+'&status='+encodeURIComponent(st));
  const {orders}=await res.json(); const tb=document.getElementById('rows'); tb.innerHTML='';
  orders.forEach(o=>{
    const tr=document.createElement('tr'); tr.className='border-b';
    tr.innerHTML=`
      <td class="p-2">${o.id}</td>
      <td class="p-2">${o.name}</td>
      <td class="p-2">${o.phone}</td>
      <td class="p-2">${o.total.toLocaleString()} ج</td>
      <td class="p-2">
        <select onchange="updateStatus(${o.id}, this.value)" class="border rounded px-2 py-1">
          ${['Pending','Confirmed','Delivered','Canceled'].map(s=>`<option ${s===o.status?'selected':''}>${s}</option>`).join('')}
        </select>
      </td>
      <td class="p-2">${o.created_at}</td>
      <td class="p-2 flex gap-2">
        <button class="bg-gray-200 px-2 rounded" onclick='toggleModal(${JSON.stringify(JSON.stringify(o.items_json,null,2))})'>عرض</button>
        <button class="bg-red-600 text-white px-2 rounded" onclick="delOrder(${o.id})">حذف</button>
      </td>`;
    tb.appendChild(tr);
  });
}
async function updateStatus(id, status){ await fetch('/admin/update/'+id, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({status})}); }
async function delOrder(id){ if(!confirm('هل أنت متأكد من حذف الطلب؟')) return; await fetch('/admin/delete/'+id, {method:'POST'}); loadOrders(); }
loadOrders();
</script>
</body></html>"""

# ================== Helpers ==================
def require_login():
    return session.get("admin") is True

# ================== Store Routes ==================
@app.route("/")
def home():
    return render_template_string(STORE_HTML)

@app.route("/thanks")
def thanks():
    # صفحة الشكر بعد نجاح إرسال الواتساب
    name = request.args.get("name","ضيفنا العزيز").strip() or "ضيفنا العزيز"
    oid  = request.args.get("id","-")
    return render_template_string(THANKS_HTML, name=name, oid=oid)

@app.route("/order", methods=["POST"])
def save_order():
    try:
        data = request.get_json(force=True)
        customer = data.get("customer", {})
        items = data.get("items", [])

        # نعيد حساب subtotal على السيرفر لمنع أي تلاعب من الفرونت
        server_subtotal = 0
        for it in items:
            try:
                server_subtotal += int(it.get("price", 0)) * int(it.get("quantity", 0))
            except Exception:
                pass

        # تحقق أساسي
        if not customer.get("name") or not customer.get("phone") or not customer.get("governorate") or not customer.get("address") or not items:
            return jsonify({"ok": False, "error": "بيانات ناقصة"}), 400

        shipping_fee = SHIPPING_FEE
        total = server_subtotal + shipping_fee
        items_str = json.dumps(items, ensure_ascii=False)

        with mysql_conn() as conn:
            with conn.cursor() as c:
                c.execute("""
                    INSERT INTO orders (name, phone, email, governorate, address, notes,
                                        items_json, subtotal, shipping_fee, total, status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Pending')
                """, (
                    customer.get("name"),
                    customer.get("phone"),
                    customer.get("email"),
                    customer.get("governorate"),
                    customer.get("address"),
                    customer.get("notes"),
                    items_str,
                    server_subtotal,
                    shipping_fee,
                    total
                ))
                oid = c.lastrowid

        # إشعار واتساب (اختياري)
        msg = (
            f"طلب جديد #{oid}\n"
            f"الاسم: {customer.get('name')}\n"
            f"هاتف: {customer.get('phone')}\n"
            f"المحافظة: {customer.get('governorate')}\n"
            f"الإجمالي: {total} جنيه (شحن {shipping_fee})\n"
            f"العنوان: {customer.get('address')}\n"
            f"المنتجات: {items_str}"
        )
        wa_res = send_whatsapp_message(msg)

        # لازم الواتساب ينجح عشان نُحوِّل لصفحة الشكر
        if not wa_res.get("ok", False):
            reason = wa_res.get("error") or wa_res.get("reason") or "سبب غير معلوم"
            return jsonify({"ok": False, "error": f"تم حفظ الطلب #{oid} لكن فشل إرسال الواتساب: {reason}. برجاء المحاولة مرة أخرى."}), 200

        # نجاح كامل → نرجّع رابط صفحة الشكر
        next_url = url_for("thanks", name=customer.get("name","ضيفنا العزيز"), id=oid)
        return jsonify({"ok": True, "order_id": oid, "next": next_url})

    except Exception as e:
        traceback.print_exc()
        return jsonify({"ok": False, "error": str(e)}), 500

# ================== Admin Routes ==================
@app.route("/admin", methods=["GET","POST"])
def admin():
    if not require_login(): return redirect(url_for("admin_login"))
    return render_template_string(ADMIN_HTML)

@app.route("/admin/login", methods=["GET","POST"])
def admin_login():
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASS:
            session["admin"] = True
            return redirect(url_for("admin"))
        return render_template_string(LOGIN_HTML, error="كلمة السر غير صحيحة")
    return render_template_string(LOGIN_HTML)

@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("admin_login"))

@app.route("/admin/api/orders")
def admin_api_orders():
    if not require_login(): return jsonify({"orders":[]}), 403
    q = request.args.get("q","").strip()
    status = request.args.get("status","").strip()
    sql = "SELECT id, name, phone, email, governorate, address, notes, items_json, subtotal, shipping_fee, total, status, created_at FROM orders"
    where = []
    params = []
    if q:
        where.append("(name LIKE %s OR phone LIKE %s)")
        like = f"%{q}%"; params += [like, like]
    if status:
        where.append("status = %s"); params.append(status)
    if where: sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC"
    with mysql_conn() as conn:
        with conn.cursor() as c:
            c.execute(sql, params)
            rows = c.fetchall()
    def parse_items(v):
        if isinstance(v, (dict, list)): return v
        try: return json.loads(v or "[]")
        except: return []
    orders = [{
        "id": r["id"], "name": r["name"], "phone": r["phone"], "email": r["email"],
        "governorate": r.get("governorate",""),
        "address": r["address"], "notes": r["notes"], "items_json": parse_items(r["items_json"]),
        "subtotal": r.get("subtotal",0), "shipping_fee": r.get("shipping_fee",0), "total": r["total"],
        "status": r["status"],
        "created_at": r["created_at"].strftime("%Y-%m-%d %H:%M:%S") if isinstance(r["created_at"], datetime) else str(r["created_at"])
    } for r in rows]
    return jsonify({"orders": orders})

@app.route("/admin/update/<int:order_id>", methods=["POST"])
def admin_update(order_id):
    if not require_login(): return jsonify({"ok":False}), 403
    status = (request.get_json() or {}).get("status","Pending")
    with mysql_conn() as conn:
        with conn.cursor() as c:
            c.execute("UPDATE orders SET status=%s WHERE id=%s", (status, order_id))
    return jsonify({"ok": True})

@app.route("/admin/delete/<int:order_id>", methods=["POST"])
def admin_delete(order_id):
    if not require_login(): return jsonify({"ok":False}), 403
    with mysql_conn() as conn:
        with conn.cursor() as c:
            c.execute("DELETE FROM orders WHERE id=%s", (order_id,))
    return jsonify({"ok": True})

@app.route("/admin/export")
def admin_export():
    if not require_login(): return "Forbidden", 403
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["id","name","phone","email","governorate","address","notes","subtotal","shipping_fee","total","status","created_at","items_json"])
    with mysql_conn() as conn:
        with conn.cursor() as c:
            c.execute("SELECT id,name,phone,email,governorate,address,notes,subtotal,shipping_fee,total,status,created_at,items_json FROM orders ORDER BY id DESC")
            for row in c.fetchall():
                created = row["created_at"].strftime("%Y-%m-%d %H:%M:%S") if isinstance(row["created_at"], datetime) else str(row["created_at"])
                items = row["items_json"] if isinstance(row["items_json"], str) else json.dumps(row["items_json"], ensure_ascii=False)
                writer.writerow([row["id"],row["name"],row["phone"],row["email"],row.get("governorate",""),row["address"],row["notes"],row.get("subtotal",0),row.get("shipping_fee",0),row["total"],row["status"],created,items])
    mem = io.BytesIO(output.getvalue().encode('utf-8-sig'))
    filename = f"orders_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return send_file(mem, as_attachment=True, download_name=filename, mimetype="text/csv")

# ===== Route اختبار واتساب (من لوحة الإدارة) =====
@app.route("/admin/test-whatsapp")
def admin_test_whatsapp():
    if not require_login():
        return "Forbidden", 403
    res = send_whatsapp_message("اختبار إشعار من Elkhmeisy ✅")
    return jsonify(res)

# ================== Run ==================
if __name__ == "__main__":
    app.run(debug=True)
