"""Laxmi Cargo and Travels - Voice LR software (SSG Softech Solution).
Bolkar/type karke LR, bill, truck report, WhatsApp par PDF (bina API key)."""
import io, json, re, sqlite3, difflib, datetime as dt
import pandas as pd
import re
import streamlit as st
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

st.set_page_config(page_title="Laxmi Cargo - LR Software", page_icon="🚚", layout="centered")
try:
    S = dict(st.secrets)
except Exception:
    S = {}
import os
PW_ROW = "__APP_PASSWORD__"   # Supabase mein password ka hash isi naam ki row mein (LR list mein nahi dikhti)
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lr.db")

# ---------- LAXMI CARGO AND TRAVELS ke apne details (Company Details page se badal sakte hain) ----------
DEFAULTS = {
    "COMPANY_NAME": "Laxmi Cargo and Travels",
    "COMPANY_ADDRESS": "Head office : Shop No.48 Balaji Tower Sector 30 A\nSanpada Navi Mumbai\nNear Sanpada Railway Station, Navi Mumbai\nMaharashtra - 400705",
    "GSTIN": "27BTKPG4561J1ZE", "MOBILES": "9137944813", "EMAIL": "surajgupta@laxmicargotravels.com", "WEBSITE": "laxmicargotravels.com",
    "LR_PREFIX": "SNP/2025-26/", "LR_START": "493", "BILL_PREFIX": "LCT/26-27/", "BILL_START": "1",
    "BANK_HOLDER": "LAXMI CARGO AND TRAVELS", "BANK_NAME": "ICICI BANK", "BANK_AC": "095605500479", "BANK_IFSC": "ICIC0000956",
    "UPI_NO": "9137944813",
    "UPI_QR": "upi://pay?pa=eazypay.587367333@icici&pn=LAXMI CARGO AND TRAVELS&tr=EZYS9137944813&cu=INR&mc=4722",
}
TABLE = re.sub(r"[^a-z0-9_]", "", str(S.get("LR_TABLE", "lr_laxmi")).lower()) or "lr_laxmi"   # Supabase mein Laxmi Cargo ki apni alag table
_HERE = os.path.dirname(os.path.abspath(__file__))
LOGO, SIGN, STAMP, NOTE, WMARK = (os.path.join(_HERE, x) for x in ("logo.png", "signature.png", "stamp.png", "note.png", "watermark.png"))
CHARGES = [("freight", "Freight Charge"), ("service", "Service Charge"), ("unloading", "Unloading Charge"), ("docket", "Docket Charge"),
           ("door", "Door To Door Charge"), ("loading", "Loading Charge")]
MODES = ["By Road", "By Train", "By Air", "By Courier"]
LR_GST = {"0": "GST nahi (0%)", "5": "5% (SGST 2.5 + CGST 2.5)", "18": "18% (SGST 9 + CGST 9)"}
SET_KEY = "__SETTINGS__"
TRIP_KEY = "__TRIPS__"

# ---------- database ----------
def db():
    c = sqlite3.connect(DB)
    c.execute("create table if not exists parties(name text primary key)")
    c.execute("create table if not exists settings(k text primary key, v text)")
    c.execute("""create table if not exists lr(id integer primary key autoincrement,
        lr_no text, date text, consignor text, consignee text, frm text, to_ text,
        truck text, packages text, packing text, descr text, weight text, cweight text,
        ftype text, freight text, advance text, created text)""")
    have = [r[1] for r in c.execute("pragma table_info(lr)")]
    for col in ("rate", "stch", "gench", "value", "invoice", "items", "data", "updated"):
        if col not in have:
            c.execute(f"alter table lr add column {col} text")
    return c

def parties():
    with db() as c:
        return [r[0] for r in c.execute("select name from parties order by name")]

@st.cache_data(ttl=30, show_spinner=False)
def _settings():
    """Company Details: online ho to Supabase (restart par na mitein), laptop par lr.db."""
    try:
        if _sb():
            return json.loads(kv_get(SET_KEY) or "{}")
        with db() as c:
            return {k: v for k, v in c.execute("select k, v from settings") if not k.startswith("__")}
    except Exception:
        return {}

def settings_save(vals):
    if _sb():
        cur = json.loads(kv_get(SET_KEY) or "{}"); cur.update(vals)
        kv_set(SET_KEY, json.dumps(cur, ensure_ascii=False))
    else:
        with db() as c:
            for k, v in vals.items():
                c.execute("insert or replace into settings values(?,?)", (k, v))
    _settings.clear()

def cfg(key, default=""):
    """Pehle app ki Company Details (database), phir secrets.toml, phir Laxmi Cargo ke apne details."""
    v = _settings().get(key)
    if v not in (None, ""):
        return v
    return str(S.get(key) or DEFAULTS.get(key) or default)

# ---------- LR storage (laptop: SQLite file | online: Supabase, taaki restart par LR na mitein) ----------
def _sb():
    u, k = str(S.get("SUPABASE_URL", "")).strip().rstrip("/"), str(S.get("SUPABASE_KEY", "")).strip()
    if not (u and k):
        return None
    h = {"apikey": k, "Content-Type": "application/json"}
    if not k.startswith("sb_"):   # purani (JWT) keys ko Authorization bhi chahiye; naye sb_secret_/sb_publishable_ keys ko nahi
        h["Authorization"] = "Bearer " + k
    return u, h

def storage_mode():
    return "Supabase (online, surakshit)" if _sb() else "Is computer ki file (lr.db)"

def _chk(r):
    if r.status_code >= 400:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")

def lr_pack(d):
    o = {k: d.get(k, "") for k in KEYS + ["date", "ftype", "wunit", "cunit", "consignor_gst", "consignee_gst", "po_no", "rate", "runit", "gst"]}
    o["sign"] = bool(d.get("sign", True)); o["items"] = d.get("items") or []
    if d.get("bill"):
        o["bill"] = d["bill"]
    if d.get("billed_in"):   # ye LR kisi doosri LR ke bill mein juda hai
        o["billed_in"] = d["billed_in"]
    if d.get("no_lr"):       # bina LR ka bill (sirf invoice)
        o["no_lr"] = True
    return o

def _from_row(r):
    if r.get("data"):
        d = json.loads(r["data"])
    else:   # purane LR (jo naye format se pehle save hue)
        d = {k: r.get(k) or "" for k in KEYS + ["date", "ftype"]}
        d["frm"], d["to"] = r.get("frm") or "", r.get("to_") or ""
        d["items"] = json.loads(r["items"]) if r.get("items") else [{"packages": r.get("packages") or "", "packing": r.get("packing") or "", "descr": r.get("descr") or ""}]
        d["sign"] = True
    for k in KEYS + ["date", "ftype"]:
        d.setdefault(k, "")
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["_updated"] = r.get("updated") or r.get("created") or ""
    return d

def _lr_all_raw():
    """Saare saved LR, sabse naya pehle."""
    sb = _sb()
    if sb:
        import requests
        out, step = [], 1000   # Supabase ek baar mein 1000 hi deta hai - isliye page karke sab laate hain
        while True:
            r = requests.get(sb[0] + f"/rest/v1/{TABLE}?select=lr_no,data,updated&order=updated.desc,lr_no.desc&limit={step}&offset={len(out)}",
                             headers=sb[1], timeout=20)
            _chk(r)
            page_ = r.json(); out += page_
            if len(page_) < step:
                break
        return [_from_row({"data": x["data"], "updated": x.get("updated")}) for x in out if not str(x.get("lr_no", "")).startswith("__")]
    with db() as c:
        c.row_factory = sqlite3.Row
        rows = [dict(x) for x in c.execute("select * from lr order by coalesce(updated, created) desc, id desc")]
    return [_from_row(x) for x in rows]

NOLR_PRE = "BINA-LR-"   # bina LR wale bill ki andar ki entry (LR list / register mein nahi dikhti)

def is_nolr(x):
    return bool((x or {}).get("no_lr")) or str((x or {}).get("lr_no", "")).startswith(NOLR_PRE)

def lr_show(no):
    """Bill / PDF par LR number; bina LR wale bill mein khaali."""
    return "" if str(no or "").startswith(NOLR_PRE) else str(no or "")

def lr_all(with_nolr=False):
    """Saare saved LR, sabse naya pehle. with_nolr=True: bina LR wale bill bhi."""
    out = _lr_all_raw()
    return out if with_nolr else [x for x in out if not is_nolr(x)]

def _norm_no(no):
    return str(no or "").strip().upper()

def lr_exists(no):
    n = _norm_no(no)
    return bool(n) and any(_norm_no(x["lr_no"]) == n for x in lr_all(True))

@st.cache_data(ttl=60, show_spinner=False)
def lr_numbers():
    """Live duplicate warning ke liye saved LR numbers (1 min cache, save par turant refresh)."""
    try:
        return {_norm_no(x["lr_no"]) for x in lr_all()}
    except Exception:
        return set()

def lr_get(no):
    """Ek saved LR (ya None)."""
    n = _norm_no(no)
    try:
        return next((x for x in lr_all(True) if _norm_no(x["lr_no"]) == n), None)
    except Exception:
        return None

def lr_save(d):
    """Naya LR jodta hai ya wahi LR number ho to usi ko update karta hai."""
    if "bill" not in d or "billed_in" not in d:   # LR edit karne par uska bill / bill ka link na mite
        old = lr_get(d.get("lr_no")) or {}
        d = dict(d)
        if "bill" not in d and old.get("bill"):
            d["bill"] = old["bill"]
        if "billed_in" not in d and old.get("billed_in"):
            d["billed_in"] = old["billed_in"]
    data = json.dumps(lr_pack(d), ensure_ascii=False)
    now = dt.datetime.now().isoformat(timespec="seconds")
    with db() as c:
        for p in (d["consignor"], d["consignee"]):
            c.execute("insert or ignore into parties values(?)", (p,))
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/" + TABLE + "?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": d["lr_no"], "data": data, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        lr_numbers.clear()
        party_names.clear(); place_names.clear(); truck_names.clear()
        remember_gst(d)
        return
    cols = ["lr_no", "date", "consignor", "consignee", "frm", "to_", "truck", "packages", "packing", "descr",
            "weight", "cweight", "ftype", "freight", "advance", "value", "invoice"]
    vals = [wtxt(d, "weight") if c_ == "weight" else wtxt(d, "cweight") if c_ == "cweight" else d.get("to" if c_ == "to_" else c_, "") for c_ in cols]
    vals += [json.dumps(d.get("items") or [], ensure_ascii=False), data, now]
    with db() as c:
        row = c.execute("select id from lr where lr_no=?", (d["lr_no"],)).fetchone()
        if row:
            c.execute("update lr set " + ",".join(f"{x}=?" for x in cols + ["items", "data", "updated"]) + " where id=?", vals + [row[0]])
        else:
            c.execute(f"insert into lr({','.join(cols)},items,data,updated,created) values({','.join('?' * (len(cols) + 4))})", vals + [now])
    lr_numbers.clear()
    party_names.clear(); place_names.clear(); truck_names.clear()
    remember_gst(d)

def next_lr_no():
    pre = cfg("LR_PREFIX", "LR")
    try:
        start = int(cfg("LR_START", "1") or 1)
    except ValueError:
        start = 1
    try:
        nums = [int(m.group(1)) for x in lr_all() if x["lr_no"].startswith(pre) and (m := re.search(r"(\d+)$", x["lr_no"]))]
    except Exception:
        nums = []
    return f"{pre}{max(nums + [start - 1]) + 1}"

def match_party(name):
    if not name:
        return name
    p = parties()
    low = {x.lower(): x for x in p}
    m = difflib.get_close_matches(name.lower(), list(low), n=1, cutoff=0.75)
    return low[m[0]] if m else name

# ---------- voice + AI ----------
# Model band ho jaaye (404) to agle model par apne aap chala jaata hai
GEM_MODELS = [m for m in [S.get("GEMINI_MODEL"), "gemini-3.5-flash-lite", "gemini-flash-latest"] if m]

@st.cache_resource
def _gem():
    # client ko cache mein sambhal ke rakhte hain, warna request ke beech band ho jaata hai
    from google import genai
    return genai.Client(api_key=S["GEMINI_API_KEY"])

def _gen(**kw):
    last = None
    for m in GEM_MODELS:
        try:
            return _gem().models.generate_content(model=m, **kw)
        except Exception as e:
            last = e
            if "404" in str(e) or "NOT_FOUND" in str(e):
                continue
            raise
    raise last

def transcribe(audio_bytes, mime="audio/wav", name="voice.wav"):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=[
            "Transcribe this Hindi/Hinglish/Marathi transport LR (docket) dictation exactly. "
            "Write names in English letters, numbers as digits. Return only the text.",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)])
        return r.text.strip()
    from openai import OpenAI
    cl = OpenAI(api_key=S["OPENAI_API_KEY"])
    r = cl.audio.transcriptions.create(
        model="whisper-1", file=(name, audio_bytes), language="hi",
        prompt="Transport LR bilty: from, to, consignor, consignee, packages, wooden box, "
               "weight kg, freight, TBB, To Pay, Paid, truck number, advance")
    return r.text

PROMPT = """Extract transport LR (docket / consignment note) fields from the spoken text (Hindi/Hinglish/Marathi/English).
Return ONLY a JSON object with these keys; use "" if not said, never guess:
lr_no (docket / LR number), date (YYYY-MM-DD or ""), consignor (sender name), consignor_addr, consignor_ph (10 digit mobile), consignor_gst (GSTIN),
consignee (receiver name), consignee_addr, consignee_ph (10 digit mobile), consignee_gst (GSTIN), frm, to, truck (uppercase, no spaces, e.g. MH43AB1234), driver (driver name), driver_ph (driver mobile),
items (LIST, one entry per different goods/item mentioned; each entry is an object with: packages (number), packing (e.g. wooden box, bori, drum), descr (goods name); example: "2 wooden box copper rod aur 5 bori chawal" gives two entries),
weight (actual weight, number exactly as said, do NOT convert), wunit (unit of actual weight: "KG", "MT" (ton/tonne/metric ton) or "Fixed" if the weight is said to be fixed; "" if not said), cweight (charged weight, number exactly as said, "" if not said), cunit (unit of charged weight, same choices),
lbh (length x breadth x height as text, e.g. 40x30x20 inch), ftype (one of TBB, To Pay, Paid, or ""), freight (freight charge, rupees number), service (service charge), unloading (unloading charge), docket (docket charge, rupees), door (door to door / door delivery charge), loading (loading charge), advance (advance RECEIVED FROM THE PARTY, rupees number), truck_adv (advance PAID TO THE DRIVER / truck owner, rupees number, e.g. "driver ko 5000 advance diya"), ltime (loading / trip time, 24 hour HH:MM),
value (declared value of goods as said, an amount or text), invoice (INVOICE NUMBER(S) / bill number as text, exactly as said, e.g. INV-2456; several invoices separated by comma), eway (e-way bill number, digits), mode (one of By Road, By Train, By Air, By Courier, or ""), remarks.
If a weight has no unit said, leave its unit "". Write names in English letters. Text: """

def extract(text):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=PROMPT + text,
            config=types.GenerateContentConfig(response_mime_type="application/json"))
        raw = r.text
    else:
        import anthropic
        cl = anthropic.Anthropic(api_key=S["ANTHROPIC_API_KEY"])
        m = cl.messages.create(model=S.get("CLAUDE_MODEL", "claude-haiku-5-5"), max_tokens=1200,
                               messages=[{"role": "user", "content": PROMPT + text}])
        raw = m.content[0].text
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    return json.loads(raw)

# ---------- Party GST (ek baar daala to yaad rehta hai) ----------
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

def _pkey(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().upper()

def gst_master(field="gstin"):
    """{PARTY NAAM: GSTIN / address / phone} - party list se."""
    try:
        return {k: v.get(field, "") for k, v in bill_parties().items() if v.get(field)}
    except Exception:
        return {}

def remember_gst(d):
    """LR save hone par Consignor/Consignee ka address, phone, GSTIN party list mein yaad rakho."""
    try:
        p = bill_parties(True); changed = False
        for who in ("consignor", "consignee"):
            nm = str(d.get(who, "") or "").strip()
            if not nm:
                continue
            rec = dict(p.get(_pkey(nm), {"name": nm, "addr": "", "tax": "NONE"})); old = dict(rec)
            for f, v in (("gstin", str(d.get(who + "_gst", "") or "").strip().upper()), ("addr", str(d.get(who + "_addr", "") or "").strip()),
                         ("phone", str(d.get(who + "_ph", "") or "").strip())):
                if v:
                    rec[f] = v
            code = state_of(rec.get("gstin"))[0]
            if code in GST_STATES:
                rec["state"] = code
            if rec != old or _pkey(nm) not in p:
                p[_pkey(nm)] = rec; changed = True
        if changed:
            kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear()
    except Exception:
        pass   # party yaad na rahe to bhi LR save ho jaana chahiye

def _party_gst_cb(who):
    """Consignor/Consignee ka naam badla to uska saved GSTIN, address, phone bhar do (na mile to pichhli party ka hatao)."""
    ss = st.session_state
    allp = bill_parties()
    rec = allp.get(_pkey(ss.get("f_" + who)), {})
    for f, k in (("gstin", "f_cnor_gst" if who == "consignor" else "f_cnee_gst"), ("addr", f"f_{who}_addr"), ("phone", f"f_{who}_ph")):
        cur = str(ss.get(k, "") or "").strip()
        if rec.get(f):
            ss[k] = rec[f]
        elif cur and cur in {v.get(f) for v in allp.values()}:
            ss[k] = ""

@st.cache_data(ttl=60, show_spinner=False)
def party_names():
    """Dropdown ke liye saved Consignor/Consignee naam: Parties list + purane LR + laptop ki list."""
    seen = {}
    def add(n):
        n = re.sub(r"\s+", " ", str(n or "")).strip()
        if n and _pkey(n) not in seen:
            seen[_pkey(n)] = n
    try:
        for v in bill_parties().values():
            add(v.get("name"))
    except Exception:
        pass
    try:
        for x in lr_all():
            add(x.get("consignor")); add(x.get("consignee"))
    except Exception:
        pass
    try:
        for n in parties():
            add(n)
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

@st.cache_data(ttl=60, show_spinner=False)
def place_names():
    """From / To dropdown ke liye purane LR ki jagah ke naam."""
    seen = {}
    try:
        for x in lr_all():
            for n in (x.get("frm"), x.get("to")):
                n = re.sub(r"\s+", " ", str(n or "")).strip()
                if n and _pkey(n) not in seen:
                    seen[_pkey(n)] = n
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

def _place_pick_cb(k):
    ss = st.session_state
    if ss.get("pick_" + k):
        ss["f_" + k] = ss["pick_" + k]

def _party_pick_cb(who):
    """Dropdown se party chuni to naam aur saved GSTIN form mein bhar do."""
    ss = st.session_state
    v = ss.get("pick_" + who)
    if v:
        ss["f_" + who] = v
        _party_gst_cb(who)

def _gst_upper_cb(k):
    st.session_state[k] = re.sub(r"\s+", "", str(st.session_state.get(k, ""))).upper()

# ---------- LR copies: 1 ya 4 (user ki choice, yaad rehti hai) ----------
def lr_all_copies():
    return [x.strip().upper() for x in str(cfg("LR_COPIES", "CONSIGNEE COPY,CONSIGNOR COPY,DRIVER COPY,TRANSPORTER COPY")).split(",") if x.strip()]

def lr_copy_mode():
    m = str(st.session_state.get("lr_ncopy") or cfg("LR_COPY_MODE", "2"))
    return m if m in ("1", "2", "all") else "2"

def lr_copy_list():
    allc = lr_all_copies()
    m = lr_copy_mode()
    return [""] if m == "1" else ["", ""] if m == "2" or not allc else allc

def _ncopy_cb(wkey):
    v = st.session_state.get(wkey, "2")
    st.session_state["lr_ncopy"] = v
    try:
        settings_save({"LR_COPY_MODE": v})
    except Exception:
        pass

def copy_choice(wkey):
    """LR PDF ki copies chunne ka option (Naya LR aur Saved LR dono jagah, ek hi choice)."""
    n = len(lr_all_copies()) or 1
    st.session_state[wkey] = lr_copy_mode()
    st.radio("LR PDF mein kitni copies?", ["2", "1", "all"], key=wkey, horizontal=True, on_change=_ncopy_cb, args=(wkey,),
             format_func=lambda v: {"1": "1 copy", "2": "2 copies ek page par (aapki LR jaisa)"}.get(v, f"{n} copies naam ke saath ({', '.join(x.title() for x in lr_all_copies())})"))

# ---------- form state ----------
MAXI = 8   # ek LR mein max item lines
KEYS = ["lr_no", "consignor", "consignor_addr", "consignor_ph", "consignee", "consignee_addr", "consignee_ph", "frm", "to", "truck",
        "driver", "driver_ph", "weight", "cweight", "lbh", "freight", "service", "unloading", "docket", "door", "loading",
        "advance", "value", "invoice", "eway", "mode", "remarks", "ltime", "truck_adv"]
CORE = ["consignor", "consignee", "frm", "to", "truck", "weight", "freight"]   # voice ke baad inmein se jo khaali ho wo bataya jaata hai
def init():
    for k in KEYS:
        st.session_state.setdefault("f_" + k, "By Road" if k == "mode" else "")
    st.session_state.setdefault("n_items", 1)
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state.setdefault(f"f_{p}_{i}", "")
    st.session_state.setdefault("f_ftype", "Paid")
    st.session_state.setdefault("f_gst", "0")
    st.session_state.setdefault("f_date", dt.date.today())
    st.session_state.setdefault("f_cnor_gst", ""); st.session_state.setdefault("f_cnee_gst", ""); st.session_state.setdefault("f_po", "")
    st.session_state.setdefault("f_rate", ""); st.session_state.setdefault("f_runit", "KG")
    if not st.session_state["f_lr_no"]:
        st.session_state["f_lr_no"] = next_lr_no()

LABEL = {"lr_no": "Docket No.", "consignor": "Consignor", "consignor_addr": "Consignor address", "consignor_ph": "Consignor phone",
         "consignee": "Consignee", "consignee_addr": "Consignee address", "consignee_ph": "Consignee phone", "frm": "From", "to": "To",
         "truck": "Truck No.", "driver": "Driver", "driver_ph": "Driver mobile", "weight": "Actual Weight", "cweight": "Charged Weight", "lbh": "L x B x H",
         "freight": "Freight Charge", "service": "Service Charge", "unloading": "Unloading Charge", "docket": "Docket Charge", "door": "Door To Door Charge",
         "loading": "Loading Charge", "advance": "Party se advance", "ltime": "Loading time", "truck_adv": "Driver/gaadi ko advance paid", "value": "Value", "invoice": "Invoice No.", "eway": "E-Way Bill No.", "mode": "Mode of Dispatch", "remarks": "Remarks"}

def apply(d):
    """Sirf wahi fields bharta hai jo bole gaye; baaki jaise hain waise rehte hain."""
    filled = []
    for k in KEYS:
        v = str(d.get(k, "") or "").strip()
        if k in ("consignor", "consignee"):
            v = match_party(v)
        if k == "mode":
            v = next((m for m in MODES if v and v.lower().replace("by ", "")[:4] in m.lower()), "")
        if k == "truck":
            v = truck_key(v)
        if k == "lr_no" and v.isdigit():   # sirf "493" bola ho to aage ka prefix khud laga do
            v = cfg("LR_PREFIX", "") + v
        if k in ("weight", "cweight"):
            u = str(d.get("wunit" if k == "weight" else "cunit", "") or "").strip() or (str(d.get("wunit", "") or "").strip() if v else "")
            v = parse_wt(f"{v} {u}")[0] if (v or (u == "Fixed" and k == "weight")) else ""
        if v:
            st.session_state["f_" + k] = v
            filled.append(LABEL[k])
            if k in ("consignor", "consignee"):
                _party_gst_cb(k)   # saved address/phone/GSTIN; bola hua address iske baad upar likh jaata hai
    items = d.get("items")
    if not isinstance(items, list):
        items = []
    items = [it for it in items if isinstance(it, dict) and any(str(it.get(x, "") or "").strip() for x in ("packages", "packing", "descr"))][:MAXI]
    if items:
        st.session_state["n_items"] = len(items)
        for i in range(MAXI):
            it = items[i] if i < len(items) else {}
            st.session_state[f"f_ipk_{i}"] = str(it.get("packages", "") or "").strip()
            st.session_state[f"f_ipack_{i}"] = str(it.get("packing", "") or "").strip()
            st.session_state[f"f_idesc_{i}"] = str(it.get("descr", "") or "").strip()
        filled.append(f"Items ({len(items)})")
    if d.get("ftype") in ("TBB", "To Pay", "Paid"):
        st.session_state["f_ftype"] = d["ftype"]
        filled.append("Freight type")
    try:
        if d.get("date"):
            st.session_state["f_date"] = dt.date.fromisoformat(d["date"])
    except ValueError:
        pass
    for who, k in (("consignor", "f_cnor_gst"), ("consignee", "f_cnee_gst")):
        g = re.sub(r"\s+", "", str(d.get(who + "_gst", "") or "")).upper()
        if g:
            st.session_state[k] = g; filled.append(who.capitalize() + " GSTIN")
    return filled

def num(x):
    try:
        return float(str(x).replace(",", "") or 0)
    except ValueError:
        return 0.0

def get_items(ss):
    out = []
    for i in range(int(ss.get("n_items", 1))):
        it = {"packages": str(ss.get(f"f_ipk_{i}", "")).strip(), "packing": str(ss.get(f"f_ipack_{i}", "")).strip(),
              "descr": re.sub(r"\s*\n\s*", " ", str(ss.get(f"f_idesc_{i}", ""))).strip()}
        if any(it.values()):
            out.append(it)
    return out

def parse_wt(text):
    """Actual Wt box ka text ('2 MT', '500 kg', '2.5 ton', 'Fixed', '5 MT fixed') ->
    (chhapne wala text, unit 'KG'/'MT'/'Fixed'). Unit na likha ho to KG."""
    t = str(text or "").strip()
    if not t:
        return "", "KG"
    low = t.lower()
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    n = m.group(0).replace(",", "") if m else ""
    fixed = "fix" in low
    low = re.sub(r"fix(ed)?", " ", low)   # '3mtfixed' jaisa likha ho to bhi MT pakde
    # number se chipka unit bhi chalega: 3MT, 3mt, 2.5ton, 500kg
    if re.search(r"(?<![a-z])(mt|m\.\s*t\.?|tons?|tonnes?|tn)(?![a-z])|टन", low):
        base = "MT"
    elif re.search(r"(kg|kgs|kilo|किलो)", low):
        base = "KG"
    else:
        base = "KG" if n else ""
    if fixed:
        return (f"{n} {base} FIXED".replace("  ", " ") if n else "FIXED"), "Fixed"
    return (f"{n} {base}" if n else t), (base or "KG")

def wtxt(d, which="weight"):
    """Chhapa jaane wala weight text: '2 MT', '500 KG', 'FIXED'."""
    return str(d.get("cweight" if which == "cweight" else "weight", "") or "").strip()

def items_summary(items):
    """DB / list / WhatsApp ke liye chhota saar."""
    pk = [it["packages"] for it in items if it["packages"]]
    try:
        total = f"{sum(float(x) for x in pk):g}" if pk else ""
    except ValueError:
        total = " + ".join(pk)
    packing = ", ".join(dict.fromkeys(it["packing"] for it in items if it["packing"]))
    descr = "; ".join(it["descr"] for it in items if it["descr"])
    return total, packing, descr

# ---------- QR code ----------
def lr_qr_text(d):
    """Offline: QR mein LR ki zaroori details (scan karne par text dikhta hai)."""
    goods = "; ".join(" ".join(x for x in (it["packages"], it["packing"], it["descr"]) if x) for it in (d.get("items") or []))
    rows = [("LR", d["lr_no"]), ("Date", dmy(d["date"])), ("From", d["frm"][:20]), ("To", d["to"][:20]), ("Cnor", d["consignor"][:28]),
            ("Cnee", d["consignee"][:28]), ("Truck", d["truck"]), ("Goods", goods[:30]), ("Wt", wtxt(d)), ("Rs", f"{_trim(lr_total(d))} {d['ftype']}")]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

import base64, hmac, hashlib


def _qr_secret():
    return str(S.get("QR_SECRET") or _auto_secret()).encode()




def lr_qr_payload(d):
    """App online ho to QR mein LR kholne ka link, warna LR ki details ka text."""
    return doc_link("L", str(d.get("lr_no", "")).strip()) or lr_qr_text(d)

def pdf_name(d):
    """PDF ki file ka naam = Consignor + LR number + date (search karna aasaan)."""
    import unicodedata
    def clean(x, n):
        t = "".join(ch if (unicodedata.category(ch)[0] in "LMN" or ch in " .-_") else " " for ch in str(x or ""))
        return re.sub(r"\s+", " ", t).strip(" .")[:n]
    try:
        ds = dt.date.fromisoformat(str(d.get("date"))).strftime("%d-%m-%Y")
    except Exception:
        ds = ""
    return " ".join(x for x in (clean(d.get("consignor"), 50), clean(d.get("lr_no"), 20), ds) if x) + ".pdf"

def fit_a4(pdf_bytes, landscape=True, margin=18):
    """Har page ko A4 par (printer ke kinare chhod kar) poora fit karo - koi column na kate."""
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return pdf_bytes
    src = fitz.open(stream=pdf_bytes, filetype="pdf")
    out = fitz.open()
    W, H = (842, 595) if landscape else (595, 842)
    for i in range(len(src)):
        r = src[i].rect
        sc = min((W - 2 * margin) / r.width, (H - 2 * margin) / r.height)
        w, h = r.width * sc, r.height * sc
        x0, y0 = (W - w) / 2, margin if not landscape else (H - h) / 2
        pg = out.new_page(width=W, height=H)
        pg.show_pdf_page(fitz.Rect(x0, y0, x0 + w, y0 + h), src, i)
    out.set_metadata(src.metadata or {})
    return out.tobytes(garbage=3, deflate=True)

def _auto_dl(data, fname, mime="application/pdf"):
    """Save ke baad PDF apne aap download (browser mein)."""
    import streamlit.components.v1 as components, time as _t
    b64 = base64.b64encode(data).decode()
    components.html(f"""<!-- {_t.time()} --><script>
(function(){{ const s = atob("{b64}"); const a = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i);
let W = window; try {{ if (window.parent && window.parent.document) W = window.parent; }} catch (e) {{}}
const l = W.document.createElement("a"); l.href = W.URL.createObjectURL(new W.Blob([a], {{type: "{mime}"}})); l.download = {json.dumps(fname)};
l.style.display = "none"; W.document.body.appendChild(l); l.click(); setTimeout(() => l.remove(), 2000); }})();
</script>""", height=0)

def _defer_cb(key):
    """Button ka kaam agle run mein (taaza details ke saath) - taaki aakhri bhara box bhi save/PDF mein aaye."""
    st.session_state["_defer"] = key

def _run_defer(key, cb, args=(), dl=None):
    ss = st.session_state
    if dl is not None and ss.get("_autodl") == key:
        ss.pop("_autodl", None)
        _auto_dl(dl[0], dl[1])
        st.download_button("⬇️ PDF download na hui ho to yahan dabayein", dl[0], file_name=dl[1], mime="application/pdf",
                           use_container_width=True, key="again_" + key)
    if ss.get("_defer") != key:
        return
    ss.pop("_defer", None)
    for m in ("msg2", "bmsg"):
        ss.pop(m, None)
    _before = {k: ss[k] for k in list(ss.keys()) if str(k).startswith(("msg", "bmsg"))}
    g = globals()
    _ob = g.get("open_bill_cb")
    if _ob:   # bill page kholna agle run ki shuruaat mein (menu ban chuka hai)
        g["open_bill_cb"] = lambda no, *a, **k: ss.__setitem__("_open_bill_next", no)
    try:
        r = cb(*args)
    finally:
        if _ob:
            g["open_bill_cb"] = _ob
    ok = r is True or (r is None and any(str(k).startswith(("msg", "bmsg")) and isinstance(v, (tuple, list)) and v and v[0] == "success"
                                         and _before.get(k) is not v for k, v in ss.items()))
    if dl is not None and ok:
        ss["_autodl"] = key
    st.rerun()

def print_button(pdf_bytes, label="🖨️ Print", key="p", auto=False):
    """Button dabate hi browser ka Print dialog khulta hai (PDF chhupi frame mein load hoti hai).
    Mobile par PDF naye tab mein khulti hai, wahan se Share > Print karein."""
    import streamlit.components.v1 as components
    b64 = base64.b64encode(pdf_bytes).decode()
    components.html(f"""
<style>
 body{{margin:0;font-family:"Source Sans Pro",sans-serif}}
 button{{width:100%;height:40px;border-radius:8px;border:1px solid rgba(49,51,63,.25);background:#fff;
   font-size:15px;cursor:pointer;color:#31333F}}
 button:hover{{border-color:#ff4b4b;color:#ff4b4b}}
</style>
<button id="b">{label}</button>
<script>
const b64 = "{b64}";
function blobUrl(){{
  const bin = atob(b64); const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([arr], {{type: "application/pdf"}}));
}}
document.getElementById("b").onclick = function(){{
  const url = blobUrl();
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ window.open(url, "_blank"); return; }}
  let f = document.getElementById("pf");
  if (f) f.remove();
  f = document.createElement("iframe");
  f.id = "pf"; f.style.position = "fixed"; f.style.width = "1px"; f.style.height = "1px";
  f.style.border = "0"; f.style.opacity = "0"; f.src = url;
  f.onload = function(){{
    setTimeout(function(){{
      try {{ f.contentWindow.focus(); f.contentWindow.print(); }}
      catch (e) {{ window.open(url, "_blank"); }}
    }}, 300);
  }};
  document.body.appendChild(f);
}};
if ({'true' if auto else 'false'} && !/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ document.getElementById("b").click(); }}
</script>""", height=44)

def pdf_to_png(pdf_bytes):
    try:
        try:
            import pymupdf as fz
        except ImportError:
            import fitz as fz
        doc = fz.open(stream=pdf_bytes, filetype="pdf")
        return doc[0].get_pixmap(dpi=140).tobytes("png")
    except Exception:
        return None

def _qr(text):
    """QR banata hai reportlab ke apne encoder se (koi extra library nahi chahiye)."""
    from reportlab.graphics.barcode import qrencoder
    q = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.L)
    q.addData(text)
    q.make()
    return q

def qr_matrix(text):
    q = _qr(text)
    n = q.getModuleCount()
    return [[bool(q.isDark(r, c)) for c in range(n)] for r in range(n)]

def qr_png(text, box=12, border=4):
    from PIL import Image
    m = qr_matrix(text)
    n = len(m)
    im = Image.new("1", ((n + 2 * border) * box,) * 2, 1)
    px = im.load()
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                for y in range((r + border) * box, (r + border + 1) * box):
                    for x in range((c + border) * box, (c + border + 1) * box):
                        px[x, y] = 0
    buf = io.BytesIO()
    im.convert("L").save(buf, "PNG")
    return buf.getvalue()

# ---------- LR PDF (Laxmi Cargo ka apna format) ----------
def make_pdf(d):
    """LAXMI CARGO AND TRAVELS ki apni LR (blue), A4 khadi page par do copy upar-neeche."""
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfbase.pdfmetrics import stringWidth
    W, H = 595.0, 842.0
    BL = (40 / 255, 40 / 255, 188 / 255)
    B, R = "Helvetica-Bold", "Helvetica"
    COMPANY = cfg("COMPANY_NAME", "Your Transport Company")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"LR {d.get('lr_no', '')}")
    imgs = {p: p for p in (LOGO, SIGN, NOTE, WMARK) if os.path.exists(p)}   # file ka naam do: photo PDF mein ek hi baar judti hai
    try:
        lrqr = qr_matrix(lr_qr_payload(d))
    except Exception:
        lrqr = None
    pay = str(cfg("UPI_QR")).strip()
    payqr = qr_matrix(pay) if pay else None

    def copy(oy, COPY):
        Y = lambda y: H - y - oy
        def T(x, y, s, sz=7.2, f=R, al="l", maxw=None, col=BL):   # y = likhai ki baseline
            s = str(s or "")
            if not s:
                return
            while maxw and stringWidth(s, f, sz) > maxw and sz > 3.6:
                sz -= 0.2
            c.setFillColorRGB(*col); c.setFont(f, sz)
            {"l": c.drawString, "c": c.drawCentredString, "r": c.drawRightString}[al](x, Y(y), s)
        def hl(x1, x2, *ys):
            c.setStrokeColorRGB(*BL); c.setLineWidth(0.6)
            for y in ys:
                c.line(x1, Y(y), x2, Y(y))
        def vl(y1, y2, *xs):
            c.setStrokeColorRGB(*BL); c.setLineWidth(0.6)
            for x in xs:
                c.line(x, Y(y1), x, Y(y2))
        def fit(s, f, w, maxl, sz=7.2, mn=4.6):
            """Dabbe mein poora aaye: pehle line todo, phir likhai chhoti karo."""
            s = re.sub(r"\s+", " ", str(s or "")).strip()
            if not s:
                return [], sz
            while True:
                ls = simpleSplit(s, f, sz, w)
                if len(ls) <= maxl or sz <= mn:
                    break
                sz -= 0.2
            if len(ls) > maxl:
                ls = ls[:maxl - 1] + [" ".join(ls[maxl - 1:])]
            return ls, sz
        def qr(mat, x, y, size):
            n = len(mat); q = size / n
            c.setFillColorRGB(1, 1, 1); c.rect(x - 1.5, Y(y + size + 1.5), size + 3, size + 3, stroke=0, fill=1)
            c.setFillColorRGB(0, 0, 0)
            for r_, row in enumerate(mat):
                for k_, v in enumerate(row):
                    if v:
                        c.rect(x + k_ * q, Y(y + (r_ + 1) * q), q + 0.06, q + 0.06, stroke=0, fill=1)

        if WMARK in imgs:
            c.drawImage(imgs[WMARK], 150, Y(372), 300, 180, preserveAspectRatio=True, anchor="c", mask="auto")
        # bahar ka dabba aur bade khane
        c.setStrokeColorRGB(*BL); c.setLineWidth(0.6); c.rect(12, Y(376.9), 570.7, 369.1, stroke=1, fill=0)
        vl(7.8, 376.9, 212.5)
        # ---- company ----
        if LOGO in imgs:
            c.drawImage(imgs[LOGO], 14, Y(72), 197, 60, preserveAspectRatio=True, anchor="c", mask="auto")
        if COPY:
            T(15, 14.5, COPY, 5.4, B)
        nm, nsz = fit(COMPANY.upper(), B, 190, 2, 15, 8)
        for i, ln in enumerate(nm):
            T(112.2, (89 if len(nm) > 1 else 98) + 18 * i, ln, nsz, B, "c", maxw=194)
        rows = [x.strip() for x in cfg("COMPANY_ADDRESS").split("\n") if x.strip()]
        if rows and cfg("MOBILES"):
            rows[-1] += " Mob. : " + cfg("MOBILES")
        rows += [f"E-mail : {cfg('EMAIL')}" if cfg("EMAIL") else "", f"Web. : {cfg('WEBSITE')}" if cfg("WEBSITE") else "", f"GSTIN : {cfg('GSTIN')}" if cfg("GSTIN") else ""]
        rows = [x for x in rows if x]
        step = min(8.4, 58.8 / max(1, len(rows)))
        for i, ln in enumerate(rows):
            T(112.2, 119.4 + step * i, ln, 7.2, B, "c", maxw=195)
        # ---- consignor / consignee ----
        hl(12, 212.5, 174, 211.9, 223.3, 234.7, 272.5, 283.9, 295.3, 331.9)
        for y0, who in ((174, "consignor"), (234.7, "consignee")):
            T(13.5, y0 + 7.3, who.upper())
            n_, ns = fit(d.get(who), B, 195, 1, 7.6, 5.6)
            a_, as_ = fit(d.get(who + "_addr"), R, 195, 2, 6.8)
            for ln in n_:
                T(13.5, y0 + 16.6, ln, ns, B, maxw=195)
            for i, ln in enumerate(a_):
                T(13.5, y0 + 25 + 8 * i, ln, as_, R, maxw=195)
            T(13.5, y0 + 45.2, "Phone:"); T(39, y0 + 45.2, d.get(who + "_ph"), 7.2, B, maxw=170)
            T(13.5, y0 + 56.6, "GSTIN:"); T(39, y0 + 56.6, str(d.get(who + "_gst", "") or "").upper(), 7.2, B, maxw=170)
        # ---- bank ----
        T(13.5, 302.6, f"Bank Name: {cfg('BANK_NAME')}", maxw=195)
        T(13.5, 311, f"{cfg('BANK_HOLDER')} A/C: {cfg('BANK_AC')}", maxw=195)
        T(13.5, 319.4, f"IFSC: {cfg('BANK_IFSC')}", maxw=195)
        T(13.5, 327.8, f"PHONE PAY GPAY: {cfg('UPI_NO')}" if cfg("UPI_NO") else "", maxw=195)
        for i, ln in enumerate(("1. No Claim will be paid in terms of damage. In case of lost of", "goods paid by the transport rules(Road,Railways,Airt)",
                                "2. Government banned goods will not be accepted.", "3. Payment will be paid within 7 days, otherwise interest will",
                                "be charged @18% p.m. (per month).")):
            T(13.5, 339.2 + 8.4 * i, ln, maxw=196)
        # ---- upar ki teen line ----
        hl(212.5, 582.7, 19.2, 30.6, 42)
        vl(7.8, 30.6, 295.3); vl(7.8, 42, 418.3)
        T(214, 15.2, "From"); T(297, 15.2, d.get("frm"), 7.6, B, maxw=119)
        T(214, 26.6, "To"); T(297, 26.6, d.get("to"), 7.6, B, maxw=119)
        T(214, 38, "MODE OF DISPATCH:"); T(290.2, 38, d.get("mode") or "By Road", 7.2, B, maxw=38)
        if d.get("truck"):
            T(330, 38, "Truck No:"); T(363, 38, d["truck"], 7.2, B, maxw=54)
        T(419.8, 15.2, "Booking Date:"); T(467.2, 15.2, dmy(d.get("date")), 7.2, B)
        T(419.8, 26.6, "Docket No:"); T(457.6, 26.6, d.get("lr_no"), 7.2, B, maxw=123)
        T(419.8, 38, "E-Way Bill No. :"); T(471.5, 38, d.get("eway"), 7.2, B, maxw=109)
        # ---- packages / weight ----
        hl(212.5, 435.1, 53.4, 64.8, 76.2)
        vl(42, 64.8, 268.9, 324.7); vl(42, 76.2, 379.9)
        pk, packing, _ds = items_summary(d.get("items") or [])
        T(240.7, 49.4, "No. of Pkg.", al="c"); T(296.8, 49.4, pk, 7.4, B, "c", maxw=52)
        T(352.2, 49.4, "Packing Type", al="c")
        _pk = re.sub(r"(\d)([A-Za-z])", r"\1 \2", re.sub(r"\s+", " ", str(packing or "")).strip())
        if _pk and stringWidth(_pk, B, 7.4) > 52 and len(simpleSplit(_pk, B, 6.3, 52)) == 2:   # lamba packing: 2 line, chhota nahi
            for i_, ln_ in enumerate(simpleSplit(_pk, B, 6.3, 52)):
                T(407.5, 46.6 + i_ * 6.1, ln_, 6.3, B, "c", maxw=52)
        else:
            T(407.5, 49.4, _pk, 7.4, B, "c", maxw=52)
        T(240.7, 60.8, "Actual Weight", al="c"); T(296.8, 60.8, wtxt(d), 7.4, B, "c", maxw=52)
        T(352.2, 60.8, "Charged Weight", al="c"); T(407.5, 60.8, wtxt(d, "cweight"), 7.4, B, "c", maxw=52)
        T(296.1, 72.2, "L        x        B        x        H", al="c"); T(407.5, 72.2, d.get("lbh"), 7.2, B, "c", maxw=52)
        T(323.7, 83.6, "Said to Contains", 7.2, B, "c")
        its = d.get("items") or []
        lines = []
        for sz in (8.6, 8, 7.4, 6.8, 6.2, 5.6, 5):
            lines = []
            for it in its:
                head = " ".join(x for x in (it["packages"], it["packing"]) if x) if len(its) > 1 else ""
                lines += simpleSplit(" - ".join(x for x in (head, it["descr"]) if x), B, sz, 213)
            if len(lines) * (sz + 2.4) <= 124:
                break
        for i, ln in enumerate(lines[:int(124 / (sz + 2.4))]):
            T(217, 97 + (sz + 2.4) * i, ln, sz, B, maxw=214)
        # ---- charges ----
        vl(42, 217.9, 484.3, 533.5); vl(42, 376.9, 435.1)
        hl(435.1, 533.5, 53.4)
        T(447.6, 49.4, "Details", al="c"); T(498.2, 49.4, "Amount", al="c"); T(556, 49.4, "Basic Freight", al="c")
        y = 53.4
        for k, lab in CHARGES:
            a_, b_ = lab.rsplit(" ", 1)
            T(436.6, y + 7.4, a_, maxw=46); T(436.6, y + 15.8, b_)
            T(531.8, y + 11.6, inr(num(d.get(k))), 7.2, B if k == "freight" else R, "r", maxw=46)
            y += 19.75; hl(435.1, 533.5, y)
        half, sg, cg = lr_tax(d)
        for i, (lab, v, f) in enumerate((("Sub Total", lr_sub(d), B), (f"SGST {half:.1f}%", sg, R), (f"CGST {half:.1f}%", cg, R), ("Grand Total", lr_total(d), B))):
            yy = 171.9 + 11.45 * i
            g_ = lab == "Grand Total"   # Grand Total bada aur bold
            if g_:
                T(436.6, yy + 8.3, lab, 7.6, B, maxw=46)
            else:
                T(436.6, yy + 7.8, lab, maxw=46)
            T(531.8, yy + (8.4 if g_ else 7.8), inr(v), 9 if g_ else 7.2, f, "r", maxw=46)
            if i < 3:
                hl(435.1, 533.5, yy + 11.45)
        T(558, 131, d.get("ftype"), 8, B, "c", maxw=46)
        # ---- invoice / value / hindi patti / words ----
        hl(212.5, 582.7, 217.9)
        hl(212.5, 435.1, 235.3, 252.7); hl(435.1, 582.7, 252.7)
        inv = str(d.get("invoice", "") or "") + (f"   PO No: {d['po_no']}" if d.get("po_no") else "")
        T(214, 228.2, "Invoice No:"); il, is_ = fit(inv, B, 180, 2, 7.2, 4.6)
        for i, ln in enumerate(il):
            T(252, (228.2 if len(il) == 1 else 225) + 7.4 * i, ln, is_, B, maxw=181)
        val = str(d.get("value", "") or "").strip()
        T(214, 245.6, "Value:"); T(236.2, 245.6, ("Rs. " + (inr(num(val)) if num(val) else val)) if val else "Rs.", 7.2, B, maxw=196)
        wl, ws = fit("Amount in Words: " + rs_words(lr_total(d)), R, 143, 4)
        for i, ln in enumerate(wl):
            T(436.6, 225.2 + 8 * i, ln, ws, maxw=144)
        c.setFillColorRGB(*BL); c.rect(212.5, Y(279.1), 222.6, 26.4, stroke=0, fill=1)
        if NOTE in imgs:
            c.drawImage(imgs[NOTE], 258, Y(274.5), 134, 19.5, mask="auto")
        T(436.6, 260, "Remarks:"); rl, rs = fit(d.get("remarks"), B, 143, 2, 6.8)
        for i, ln in enumerate(rl):
            T(436.6, 268 + 7.4 * i, ln, rs, B, maxw=143)
        hl(212.5, 582.7, 279.1)
        # ---- acknowledgement + QR ----
        T(214, 289.4, "Acknowledgement"); T(214, 297.8, "Received the goods in order & intact condition")
        if lrqr:
            qr(lrqr, 216, 302.5, 51)
            T(241.5, 359, "Scan: LR details", 4.6, R, "c")
        T(327.2, 332.6, "Consignee's Signature", al="c"); T(327.2, 341, "and Seal/Name", al="c")
        T(215.2, 370.5, "Date and Time:")
        if payqr:
            qr(payqr, 369.5, 300.5, 62)
            T(400.5, 370, "Scan & Pay (UPI)", 5.4, B, "c")
        fw = stringWidth("For, ", R, 7.2); cn = COMPANY.upper(); cs = 7.2
        while fw + stringWidth(cn, B, cs) > 142 and cs > 4:
            cs -= 0.2
        x0 = 509 - (fw + stringWidth(cn, B, cs)) / 2
        T(x0, 301.4, "For,"); T(x0 + fw, 301.4, cn, cs, B)
        if d.get("sign", True) and SIGN in imgs:
            c.drawImage(imgs[SIGN], 438.4, Y(351), 141, 46.8, preserveAspectRatio=True, anchor="c", mask="auto")
        T(509, 356.6, "Authorized Signatory", al="c")

    cps = lr_copy_list()
    for i, cp in enumerate(cps):
        if i % 2 == 0:
            if i:
                c.showPage()
            c.setFillColorRGB(1, 1, 1); c.rect(0, 0, W, H, fill=1, stroke=0)
            m = 7.0; c.translate(m, m * H / W); c.scale((W - 2 * m) / W, (W - 2 * m) / W)   # kinaron se thoda andar - print mein na kate
        copy(0 if i % 2 == 0 else 378.1, cp)
    c.save()
    return buf.getvalue()


def prep_png(data, ink=None, max_w=700):
    """Logo/signature ki photo ko transparent PNG banata hai (light ya kaale background se)."""
    from PIL import Image, ImageFilter, ImageDraw
    im = Image.open(io.BytesIO(data))
    im.load()
    if im.width > 1100:
        im = im.resize((1100, int(im.height * 1100 / im.width)), Image.LANCZOS)
    if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 250:
        out = im.convert("RGBA")
    else:
        g = im.convert("L")
        mean = g.resize((1, 1), Image.BOX).getpixel((0, 0))
        if mean > 100:      # halka background (safed/copy ka kaagaz), gehri lakeer
            import numpy as np
            a = np.asarray(im.convert("RGB")).astype(np.float32)
            gg = a.mean(axis=2)
            gi = Image.fromarray(gg.astype(np.uint8))
            bg = np.asarray(gi.filter(ImageFilter.MaxFilter(23)).filter(ImageFilter.GaussianBlur(18))).astype(np.float32)
            al = np.clip((np.clip(bg - gg, 0, 255) - 38) / 45.0, 0, 1)
            al = al ** 0.7                               # halki lakeer thodi gehri
            strong = al > 0.8
            if ink:
                col = tuple(ink)                         # signature: tay kiya hua ink rang
            else:                                        # logo: photo ka apna rang (aam taur par kaala)
                col = tuple(int(x) for x in (np.median(a[strong], axis=0) if strong.sum() > 50 else (0, 0, 0)))
            out = Image.new("RGBA", im.size, col + (0,))
            out.putalpha(Image.fromarray((al * 255).astype(np.uint8)))
        else:               # kaala background, patli outline wali lakeer
            mask = g.point(lambda v: 255 if v > 8 else 0).filter(ImageFilter.MaxFilter(3))
            fl = mask.copy()
            ImageDraw.floodfill(fl, (0, 0), 128)
            filled = fl.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.MinFilter(3))
            alpha = filled.filter(ImageFilter.GaussianBlur(1.2))
            out = Image.new("RGBA", im.size, tuple(ink or (10, 25, 140)) + (0,))
            out.putalpha(alpha)
    box = out.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    if box:
        m = 6
        out = out.crop((max(0, box[0] - m), max(0, box[1] - m), min(out.width, box[2] + m), min(out.height, box[3] + m)))
    if out.width > max_w:
        out = out.resize((max_w, int(out.height * max_w / out.width)), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()

# ---------- WhatsApp par PDF bhejna (Meta WhatsApp Cloud API) ----------

def wa_number(raw):
    """Pehla mobile number, 91 ke saath. Sahi na ho to ''."""
    for part in re.split(r"[,/;\n]", str(raw or "")):
        n = "".join(ch for ch in part if ch.isdigit()).lstrip("0")
        if len(n) == 10:
            return "91" + n
        if 11 <= len(n) <= 15:
            return n
    return ""



MIME = {"wav": "audio/wav", "mp3": "audio/mp3", "m4a": "audio/aac", "aac": "audio/aac",
        "ogg": "audio/ogg", "opus": "audio/ogg", "oga": "audio/ogg", "flac": "audio/flac"}

def do_fill():
    ss = st.session_state
    text = ss.get("spoken", "").strip()
    g = ss.get("audio_gen", 0)
    up, mic = ss.get(f"upl_{g}"), ss.get(f"mic_{g}")
    src = up or mic
    try:
        if not (S.get("GEMINI_API_KEY") or S.get("ANTHROPIC_API_KEY")):
            ss["msg"] = ("error", "API key nahi mili. .streamlit/secrets.toml mein GEMINI_API_KEY daalein, phir app dobara chalayein. Tab tak form haath se bhar sakte hain.")
            return
        if src is not None:
            data = src.getvalue()
            h = hash(data)
            if ss.get("last_audio") != h or not text:
                ext = (src.name.rsplit(".", 1)[-1].lower() if up else "wav")
                mime = MIME.get(ext, "audio/wav")
                fname = "voice." + ("ogg" if ext in ("opus", "oga") else ext)
                ss["spoken"] = text = transcribe(data, mime, fname)
                ss["last_audio"] = h
        if not text:
            ss["msg"] = ("warning", "Pehle bolein, audio file upload karein ya likhein.")
            return
        filled = apply(extract(text))
        empty = [LABEL[k] for k in CORE if not ss["f_" + k]]
        if not get_items(ss):
            empty.insert(0, "Items")
        if filled:
            m = f"{len(filled)} field bhare: " + ", ".join(filled) + "."
            if empty:
                m += " Baaki haath se bharein: " + ", ".join(empty) + "."
            ss["msg"] = ("success", m + " Check karke theek karein.")
        else:
            ss["msg"] = ("warning", "Awaaz/text mein koi field nahi mila. Form haath se bhar sakte hain, ya dobara bolkar dekhein.")
    except Exception as e:
        ss["msg"] = ("error", f"Error: {e}")

def add_item():
    if st.session_state["n_items"] < MAXI:
        st.session_state["n_items"] += 1

def del_item():
    n = st.session_state["n_items"]
    if n > 1:
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{n - 1}"] = ""
        st.session_state["n_items"] = n - 1

def _lr_key_del(key):
    """Edit mein LR ka number badla (ya purane number mein space tha) to purani entry hatao."""
    sb = _sb()
    if sb:
        import requests
        _chk(requests.delete(sb[0] + "/rest/v1/" + TABLE, headers=sb[1], params={"lr_no": "eq." + str(key)}, timeout=20))
    else:
        with db() as c:
            c.execute("delete from lr where lr_no=?", (str(key),))
    st.cache_data.clear()


def save_current(d, auto=False):
    """LR ko save/update karta hai. auto=True: PDF download par apne aap."""
    ss = st.session_state
    no = str(d.get("lr_no", "")).strip()
    d = dict(d, lr_no=no)   # LR number ke aage-peeche ka space hata do
    _old_edit = ss.get("edit_lr")
    if not no or not d["consignor"] or not d["consignee"]:
        ss["msg2"] = ("warning" if auto else "error", "LR No, Consignor aur Consignee zaroori hain" + (" - isliye LR save nahi hua." if auto else "."))
        return False
    try:
        if lr_exists(no) and _norm_no(_old_edit) != _norm_no(no):
            ss["msg2"] = ("error", f"LR {no} pehle se saved hai, naya save nahi hua. LR number badlein, ya 'Saved LR' se use edit karein.")
            return False
        was = _norm_no(_old_edit) == _norm_no(no)
        lr_save(d)
        if str(_old_edit or "").strip() and str(_old_edit) != no:   # number badla / purane mein space tha
            try:
                _lr_key_del(_old_edit)
            except Exception:
                pass
        ss["edit_lr"] = no
        ss["msg2"] = ("success", f"LR {no} " + ("update ho gaya." if was else "save ho gaya."))
        return True
    except Exception as e:
        ss["msg2"] = ("error", f"LR save nahi hua: {e}")
        return False

def save_print_cb(d):
    """Save + Print: pehle LR save, phir print khulega."""
    if save_current(d):
        st.session_state["do_print_lr"] = True

def dl_cb(d):
    save_current(d, auto=True)

def edit_lr_cb(d):
    for _pick_clear_ in ("consignor", "consignee", "frm", "to"):
        st.session_state["pick_" + _pick_clear_] = None
    ss = st.session_state
    for k in KEYS:
        ss["f_" + k] = str(d.get(k, "") or "")
    if ss["f_mode"] not in MODES:
        ss["f_mode"] = "By Road"
    items = d.get("items") or []
    ss["n_items"] = max(1, min(len(items), MAXI))
    for i in range(MAXI):
        it = items[i] if i < len(items) else {}
        ss[f"f_ipk_{i}"] = str(it.get("packages", "") or "")
        ss[f"f_ipack_{i}"] = str(it.get("packing", "") or "")
        ss[f"f_idesc_{i}"] = str(it.get("descr", "") or "")
    ss["f_ftype"] = d.get("ftype") if d.get("ftype") in ("TBB", "To Pay", "Paid") else "Paid"
    ss["f_gst"] = d.get("gst") if d.get("gst") in LR_GST else "0"
    ss["f_sign"] = bool(d.get("sign", True))
    ss["f_cnor_gst"] = d.get("consignor_gst") or ""
    ss["f_cnee_gst"] = d.get("consignee_gst") or ""
    ss["f_po"] = d.get("po_no", "")
    ss["f_rate"] = str(d.get("rate", "") or "")
    ss["f_runit"] = d.get("runit") if d.get("runit") in RATE_UNITS else "KG"
    try:
        ss["f_date"] = dt.date.fromisoformat(str(d.get("date")))
    except ValueError:
        ss["f_date"] = dt.date.today()
    ss["edit_lr"] = d["lr_no"]
    ss["page"] = "Naya LR"

def _lr_rate_cb():
    """LR form: Rate, unit ya weight badla to Freight = Charged Weight (na ho to Actual) x Rate."""
    ss = st.session_state
    w = parse_wt(ss.get("f_cweight", ""))[0] or parse_wt(ss.get("f_weight", ""))[0]
    a = rate_amount(w, ss.get("f_rate"), ss.get("f_runit"))
    if a is not None:
        ss["f_freight"] = _trim(a)

@st.fragment
def _party_block():
    """Consignor/Consignee aur From/To: dropdown chunne par sirf ye hissa dobara chalta hai - jaldi select hota hai."""
    for who, gk in (("consignor", "f_cnor_gst"), ("consignee", "f_cnee_gst")):
        st.selectbox(f"📋 Saved {who} chunein", party_names(), index=None, key="pick_" + who,
                     placeholder="Naam type karke dhoondhein, ya neeche naya naam likhein",
                     on_change=_party_pick_cb, args=(who,))
        n1, n2, n3 = st.columns([1.8, 1, 1.3])
        n1.text_input(who.capitalize(), key="f_" + who, on_change=_party_gst_cb, args=(who,))
        n2.text_input("Phone / WhatsApp", key=f"f_{who}_ph", placeholder="10 ank")
        n3.text_input("GSTIN", key=gk, on_change=_gst_upper_cb, args=(gk,), placeholder="ek baar daalein, yaad rahega")
        st.text_input(f"{who.capitalize()} ka address", key=f"f_{who}_addr")
        g = str(st.session_state.get(gk, "")).strip()
        if g and not GSTIN_RE.match(g):
            st.caption(f"⚠️ {who.capitalize()} ka GSTIN sahi nahi lag raha (15 akshar, jaise 27BTKPG4561J1ZE)")
    c1, c2 = st.columns(2)
    for col_, k, lab in ((c1, "frm", "From"), (c2, "to", "To")):
        col_.selectbox(f"📋 Saved {lab} chunein", place_names(), index=None, key="pick_" + k,
                       placeholder="Jagah type karke dhoondhein", on_change=_place_pick_cb, args=(k,))
        col_.text_input(lab, key="f_" + k)
    _okp = all(str(st.session_state.get("f_" + _w) or "").strip() for _w in ("consignor", "consignee"))
    if not st.session_state.get("_pb_full") and st.session_state.get("_pb_okp") != _okp:
        st.session_state["_pb_okp"] = _okp
        st.rerun()   # dono party bhar gaye/khaali hue: poora page taaza (Save button chalu/band)
    st.session_state["_pb_okp"] = _okp

def reset_form():
    for _pick_clear_ in ("consignor", "consignee", "frm", "to"):
        st.session_state["pick_" + _pick_clear_] = None
    st.session_state["edit_lr"] = None
    st.session_state["n_items"] = 1
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{i}"] = ""
    for k in KEYS:
        st.session_state["f_" + k] = ""
    st.session_state["f_ftype"] = "Paid"; st.session_state["f_gst"] = "0"; st.session_state["f_mode"] = "By Road"
    st.session_state["f_cnor_gst"] = ""; st.session_state["f_cnee_gst"] = ""; st.session_state["f_po"] = ""
    st.session_state["f_rate"] = ""; st.session_state["f_runit"] = "KG"
    st.session_state["wa_lr_snap"] = None
    st.session_state["spoken"] = ""
    st.session_state["last_audio"] = None
    # mic recording aur upload ki hui file bhi hatao: naya key = naya khaali widget
    _g = st.session_state.get("audio_gen", 0)
    for _k in (f"mic_{_g}", f"upl_{_g}"):
        st.session_state.pop(_k, None)
    st.session_state["audio_gen"] = _g + 1

# ---------- BILL / INVOICE (har LR ka ek bill, GST invoice format) ----------
GST_STATES = {"01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra & Nagar Haveli and Daman & Diu", "27": "Maharashtra", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman & Nicobar Islands",
    "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory"}
TAX_OPTS = {   # RCM: table dikhe, total mein nahi judta | 5% / 18%: total mein judta hai | Non GST: kuch nahi chhapta
    "NONE": "Non GST",
    "RCM5": "GST (RCM 5%)",
    "FCM5": "GST 5% (total mein jude)",
    "FCM18": "GST 18% (total mein jude)",
}

def tax_mode(v):
    v = str(v or "")
    return "RCM5" if v.startswith("RCM") else v if v in TAX_RATE else "NONE"
TAX_RATE = {"NONE": 0, "RCM5": 5, "FCM5": 5, "FCM12": 12, "FCM18": 18}

def state_of(gstin, fallback=""):
    """GSTIN ke pehle 2 ank se state code. Na ho to fallback code."""
    g = str(gstin or "").strip()
    code = g[:2] if len(g) >= 2 and g[:2].isdigit() else str(fallback or "")
    return code, GST_STATES.get(code, "")

def inr(x):
    """Indian style: 1,23,456.00"""
    v = round(float(x or 0) + 1e-9, 2)
    neg = v < 0; v = abs(v)
    whole, dec = f"{v:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = head + "," + tail
    return ("-" if neg else "") + whole + "." + dec

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
def _w99(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))
def _w999(n):
    h, r = divmod(n, 100)
    return ((_ONES[h] + " Hundred" + (" " if r else "")) if h else "") + (_w99(r) if r else "")
def words_in(n):
    n = int(n)
    if n == 0:
        return "Zero"
    out = []
    for div, name in ((10 ** 7, "Crore"), (10 ** 5, "Lakh"), (1000, "Thousand")):
        q, n = divmod(n, div)
        if q:
            out.append((words_in(q) if q > 99 else _w99(q)) + " " + name)
    if n:
        out.append(_w999(n))
    return " ".join(out)
def amount_words(x):
    v = round(float(x or 0) + 1e-9, 2)
    r, p = int(v), int(round((v - int(v)) * 100))
    return "INR " + words_in(r) + (f" and {words_in(p)} paise" if p else "") + " Only"

def tax_calc(b):
    """(rate, igst?, taxable, half/igst amount, total tax, grand total)"""
    mode = tax_mode(b.get("tax")); rate = TAX_RATE.get(mode, 0)
    taxable = num(b.get("amount"))
    comp = state_of(cfg("GSTIN"), "27")[0] or "27"
    buyer = b.get("buyer_state") or comp
    igst = buyer != comp
    tax = round(taxable * rate / 100, 2)
    grand = taxable + (tax if mode.startswith("FCM") else 0)
    return rate, igst, taxable, tax, grand

def fmt_d(x):
    try:
        return dt.date.fromisoformat(str(x)).strftime("%d-%b-%y")
    except ValueError:
        return str(x or "")

# ---- chhoti key-value jagah (online: Supabase special row, laptop: settings) ----
def kv_get(key):
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/{TABLE}?select=data&lr_no=eq.{key}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k=?", (key,)).fetchone()
    return r[0] if r and r[0] else ""

def kv_set(key, val):
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/" + TABLE + "?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": key, "data": val, "updated": "2000-01-01T00:00:00Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values(?,?)", (key, val))

PARTY_KEY = "__BILL_PARTIES__"
def bill_parties(strict=False):
    """strict=True: save karne se pehle - internet fail ho to error, taaki purani parties khaali list se na mitein."""
    try:
        return json.loads(kv_get(PARTY_KEY) or "{}")
    except Exception:
        if strict:
            raise
        return {}

def bill_party_save(name, addr, gstin, state, tax, phone=None):
    if not str(name).strip():
        return
    p = bill_parties(True)
    rec = dict(p.get(_pkey(name), {}))
    rec.update({"name": str(name).strip(), "addr": addr, "gstin": str(gstin).strip().upper(), "state": state, "tax": tax})
    if phone is not None:
        rec["phone"] = str(phone).strip()
    p[_pkey(name)] = rec
    kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear()

def bill_party_delete(name):
    p = bill_parties(True)
    if p.pop(_pkey(name), None) is not None:
        kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear()

def bill_numbers(skip_lr=None, rows=None):
    out = {}
    try:
        for x in (rows if rows is not None else lr_all(True)):
            b = x.get("bill") or {}
            if b.get("inv_no") and _norm_no(x["lr_no"]) != _norm_no(skip_lr):
                out[_norm_no(b["inv_no"])] = x["lr_no"]
    except Exception:
        pass
    return out

def next_bill_no():
    pre = cfg("BILL_PREFIX", "INV/")
    try:
        start = int(cfg("BILL_START", "1") or 1)
    except ValueError:
        start = 1
    best = None   # sabse bada (aakhri) bill number - prefix chahe jo ho
    for k in bill_numbers():
        m = re.search(r"(\d+)$", k)
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), k[:m.start()], len(m.group(1)))
    if best is None or best[0] < start:
        return f"{pre}{start}"
    n, p, w = best   # jaise aakhri 234 tha to 235 (aage ke 0 bhi wahi rahenge: 009 -> 010)
    return f"{p}{str(n + 1).zfill(w)}"

def lr_line(d):
    """Ek LR se bill ki ek line: LR no, description, quantity, amount (freight + baaki charges, GST se pehle)."""
    qty = "1 Fixed"
    w = wtxt(d, "cweight") or wtxt(d)
    m = re.match(r"\s*(\d[\d,]*(?:\.\d+)?)\s*(MT|KG)\s*$", w)
    if m:
        qty = f"{m.group(1)} {m.group(2)}"
    extra, etxt = lr_extra(d)
    descr = f"{d.get('consignor', '')} {d.get('frm', '')} TO {d.get('consignee', '')} {d.get('to', '')}" + (f" (FREIGHT {_trim(num(d.get('freight')))}, {etxt})" if extra else "")
    return {"lr_no": str(d.get("lr_no", "")), "descr": re.sub(r"\s+", " ", descr).strip().upper(), "qty": qty,
            "rate": str(d.get("rate", "") or ""),
            "runit": d.get("runit") if (d.get("runit") in ("MT", "KG", "FIXED") and num(d.get("rate"))) else (m.group(2) if m else "FIXED"),
            "amount": _trim(lr_sub(d)) if lr_sub(d) else ""}

RATE_UNITS = {"MT": "Per MT", "KG": "Per KG", "FIXED": "Fixed"}

def rate_txt(x):
    """Bill par rate: jaise '850.00/MT' ya '2.50/KG'; rate na ho to khaali."""
    r = num(x.get("rate"))
    if not r:
        return ""
    u = str(x.get("runit") or "").upper()
    return inr(r) + (f"/{u}" if u in ("MT", "KG") else "")

def rate_amount(qty, rate, unit):
    """Quantity x Rate (MT/KG badal kar). Fixed ho to rate hi amount. Na bane to None."""
    r = num(rate)
    if not r:
        return None
    unit = str(unit or "").upper()
    if unit == "FIXED":
        return round(r, 2)
    m = re.match(r"\s*([\d,]*\.?\d+)\s*([A-Za-z]*)", str(qty or ""))
    if not m:
        return None
    q = float(m.group(1).replace(",", "")); qu = m.group(2).upper()
    if qu == "MT" and unit == "KG":
        q *= 1000
    elif qu == "KG" and unit == "MT":
        q /= 1000
    return round(q * r, 2)

def bill_lines(d, b):
    """Bill ki saari lines (purane ek-LR wale bill ke liye bhi)."""
    ls = [x for x in (b.get("lines") or []) if isinstance(x, dict)]
    if ls:
        return ls
    return [{"lr_no": str(d.get("lr_no", "")), "descr": b.get("descr", ""), "qty": b.get("qty", ""),
             "rate": b.get("rate", ""), "runit": b.get("runit", ""), "amount": b.get("amount", "")}]

def qty_total(lines):
    """Sab line ka unit ek ho to jod (jaise 3 Fixed), warna khaali."""
    tot, unit = 0.0, None
    for ln in lines:
        m = re.match(r"\s*([\d,]*\.?\d+)\s*(.*)$", str(ln.get("qty", "") or ""))
        if not m:
            return ""
        u = m.group(2).strip().upper()
        if unit is None:
            unit = u
        elif u != unit:
            return ""
        tot += float(m.group(1).replace(",", ""))
    if unit is None:
        return ""
    u0 = next((re.match(r"\s*[\d,.]+\s*(.*)$", str(l.get("qty"))).group(1).strip() for l in lines), unit)
    return f"{tot:g} {u0}"

def _bill_defaults_lr(d):
    """LR se bill ke shuru ke details."""
    ln = lr_line(d)
    qty, descr = ln["qty"], ln["descr"]
    return {"lines": [ln], "lrs": [str(d.get("lr_no", ""))], "inv_no": next_bill_no(), "inv_date": str(dt.date.today()), "bill_to": "Consignor",
            "buyer": d.get("consignor", ""), "ship_same": True, "shipto": d.get("consignee", ""),
            "dn": d.get("lr_no", ""), "dn_date": str(d.get("date", "")), "disp_doc": d.get("lr_no", ""),
            "through": (d.get("mode") or "By Road").upper(), "dest": d.get("to", ""), "vehicle": d.get("truck", ""),
            "ref": "", "order": d.get("po_no", ""), "other": (f"E-Way Bill {d['eway']}" if d.get("eway") else ""), "lading": "", "remarks": "",
            "descr": descr, "hsn": "996791", "qty": qty,
            "amount": ln["amount"], "sign": True}

def bill_defaults(d, *a, **k):
    """LR se bill ke shuru ke details (bina LR ho to sab khaali)."""
    b = _bill_defaults_lr(d, *a, **k)
    if is_nolr(d):
        if str(b.get("inv_no", "")).startswith(NOLR_PRE):   # bill no. LR no. se banta tha - bina LR mein naya number
            try:
                _u = {str((x.get("bill") or {}).get("inv_no", "")).strip().upper() for x in lr_all(True)}
            except Exception:
                _u = set()
            _n = 1
            while f"B-{_n}" in _u:
                _n += 1
            b["inv_no"] = f"B-{_n}"
        for k_ in ("buyer", "shipto", "dn", "disp_doc", "through", "dest", "vehicle", "descr", "qty", "amount", "rate", "lading"):
            if k_ in b:
                b[k_] = ""
        if "bill_to" in b:
            b["bill_to"] = "Doosri party"
        b["lines"] = [{"lr_no": d["lr_no"], "descr": "", "qty": "", "rate": "", "runit": "FIXED", "amount": ""}]
        b["lrs"] = [d["lr_no"]]
    return b

def _rupee(c, x, y, sz):
    """Rupee ka nishaan (Helvetica mein nahi hota), x,y = baseline ka baayan kona."""
    w = sz * 0.55; t = y + sz * 0.70
    c.setLineWidth(sz * 0.07); c.setStrokeColorRGB(0, 0, 0)
    c.line(x, t, x + w, t); c.line(x, t - sz * 0.22, x + w, t - sz * 0.22)
    p = c.beginPath(); p.moveTo(x, t); p.curveTo(x + w * 0.95, t, x + w * 0.95, t - sz * 0.42, x, t - sz * 0.42)
    c.drawPath(p, stroke=1, fill=0)
    c.line(x, t - sz * 0.42, x + w * 0.8, y)
    return w + sz * 0.25

BANK_FIELDS = [("BANK_HOLDER", "A/c Holder (bank khate ka naam)", ""), ("BANK_NAME", "Bank ka naam", ""), ("BANK_AC", "Bank A/c No.", ""),
               ("BANK_BRANCH", "Bank Branch ka address (sirf bill par, na ho to khaali)", ""), ("BANK_IFSC", "IFSC Code", ""),
               ("UPI_NO", "PhonePe / GPay number", ""), ("UPI_QR", "Payment QR ka UPI link (upi://pay?...) - LR aur bill par QR isi se banta hai", "")]

def bank_details():
    return [(lab, cfg(k, dflt).strip()) for (k, _l, dflt), lab in zip(BANK_FIELDS[:6], ("A/c Holder", "Bank Name", "A/c No.", "Branch", "IFSC Code", "PhonePe / GPay"))
            if cfg(k, dflt).strip()]


def stamp_parts():
    """Stamp ko do hisson mein kaato (upar naam, neeche Proprietor) - beech mein sign ki jagah."""
    from PIL import Image
    im = Image.open(STAMP).convert("RGBA")
    al, w_ = im.getchannel("A").tobytes(), im.width
    rows = [max(al[y * w_:(y + 1) * w_]) > 60 for y in range(im.height)]
    ys = [y for y, r in enumerate(rows) if r]
    cut = None
    for p, q in zip(ys, ys[1:]):
        if q - p > im.height * 0.08 and (cut is None or q - p > cut[1] - cut[0]):
            cut = (p, q)
    pieces = [im.crop((0, 0, im.width, cut[0] + 3)), im.crop((0, cut[1] - 3, im.width, im.height))] if cut else [im]
    out = []
    for pc in pieces:
        bio = io.BytesIO(); pc.save(bio, "PNG"); bio.seek(0); out.append((bio, pc.height))
    return out, im.width

def make_bill_pdf(d, b):
    """Tax Invoice - halke neele patte (colourful), A4."""
    from reportlab.lib.utils import simpleSplit, ImageReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    W, H = 595.0, 842.0
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"Invoice {b.get('inv_no', '')}")
    BLUE, BLUE2, LINE = (0.90, 0.91, 0.99), (0.80, 0.82, 0.97), (0.16, 0.16, 0.74)
    NAVY, ORANGE, BLACK = (0.12, 0.12, 0.62), (0.80, 0.10, 0.10), (0, 0, 0)   # Laxmi ka blue aur laal
    B, R = "Helvetica-Bold", "Helvetica"
    X0, X1 = 16.0, 579.0
    XR = 352.0   # daayein khane ki shuruat
    Y = lambda y: H - y

    def T(x, y, s, sz=7.5, f=B, al="l", maxw=None, col=BLACK):
        s = str(s or "")
        if not s:
            return
        while maxw and stringWidth(s, f, sz) > maxw and sz > 4:
            sz -= 0.25
        c.setFillColorRGB(*col); c.setFont(f, sz)
        {"l": c.drawString, "c": c.drawCentredString, "r": c.drawRightString}[al](x, Y(y), s)
    def KV(x, y, k, v, maxw=200, sz=7.5):
        """'Label: value' - label neela, value kaala."""
        k = k + ":"
        T(x, y, k, sz, B, col=NAVY)
        T(x + stringWidth(k, B, sz) + 4, y, v, sz, B, maxw=max(20, maxw - stringWidth(k, B, sz) - 4))
    def L(x1, y1, x2, y2, w=0.6):
        c.setStrokeColorRGB(*LINE); c.setLineWidth(w); c.line(x1, Y(y1), x2, Y(y2))
    def BAND(y1, y2, col=BLUE, x1=X0, x2=X1):
        c.setFillColorRGB(*col); c.rect(x1, Y(y2), x2 - x1, y2 - y1, stroke=0, fill=1)
    def wrap(s, f, sz, w):
        out = []
        for part in str(s or "").split("\n"):
            out += simpleSplit(part, f, sz, w) or [""]
        return out

    COMPANY = cfg("COMPANY_NAME", "Your Transport Company")
    cg = str(cfg("GSTIN")).strip().upper()
    ccode, cstate = state_of(cg, "27")
    rate, igst, taxable, tax, grand = tax_calc(b)
    mode = tax_mode(b.get("tax"))
    blines = bill_lines(d, b)
    lrs = b.get("lrs") or [str(d.get("lr_no", ""))]
    copies = [x.strip().upper() for x in str(cfg("BILL_COPIES", "ORIGINAL FOR RECIPIENT")).split(",") if x.strip()] or [""]

    for COPY in copies:
        c.setFillColorRGB(1, 1, 1); c.rect(0, 0, W, H, stroke=0, fill=1)
        BAND(10, 14)
        if COPY:
            T(X1, 24, f"({COPY})", 7.5, B, "r")
        T(W / 2, 33, "INVOICE", 10, B, "c", col=NAVY)

        # ---------- company patti ----------
        if os.path.exists(LOGO):
            try:
                c.drawImage(ImageReader(LOGO), X0 + 3, Y(103), 92, 62, preserveAspectRatio=True, anchor="c", mask="auto")
            except Exception:
                pass
        T(W / 2 + 40, 62, COMPANY.upper(), 25, B, "c", maxw=X1 - X0 - 118, col=ORANGE)   # bada naam
        yy = 77
        for ln in wrap(cfg("COMPANY_ADDRESS").upper().replace("\n", ", "), B, 7.5, 430)[:2]:
            T(W / 2 + 40, yy, ln, 7.5, B, "c", maxw=430); yy += 9
        mob = ", ".join(m.strip() for m in str(cfg("MOBILES")).split(",") if m.strip())
        info = "  |  ".join(x for x in (f"Mob: {mob}" if mob else "", cfg("EMAIL"), cfg("WEBSITE"), f"PAN: {cg[2:12]}" if len(cg) == 15 else "") if x)
        if info:
            T(W / 2 + 40, min(yy, 102), info, 7, B, "c", maxw=430)
        BAND(106, 119, BLUE2)
        T(W / 2, 115.5, f"GSTIN/UIN: {cg}" + (f"      State Name: {cstate}, Code: {ccode}" if cstate else ""), 8, B, "c")
        L(X0, 106, X1, 106); L(X0, 119, X1, 119)

        # ---------- Buyer + Invoice ki details ----------
        def party(y0, label, name, addr, gstin, scode, with_gst=True):
            T(X0 + 6, y0, label, 7.5, B, col=NAVY)
            yv = y0 + 10
            T(X0 + 6, yv, str(name or "").upper(), 8, B, maxw=XR - X0 - 16); yv += 9.5
            for ln in wrap(str(addr or "").upper(), B, 7.2, XR - X0 - 16)[:4]:
                T(X0 + 6, yv, ln, 7.2, B); yv += 9
            sname = GST_STATES.get(scode or "", "")
            if sname:
                T(X0 + 6, yv, f"State Name: {sname}   Code: {scode}", 7.2, B); yv += 9
            if gstin and with_gst:
                KV(X0 + 6, yv, "GSTIN/UIN", gstin, 300, 7.2); yv += 9
            return yv
        y0 = 129
        ly = party(y0, "Buyer (Bill to)", b.get("buyer"), b.get("buyer_addr"), b.get("buyer_gstin"), b.get("buyer_state"))
        lrs = [x for x in (lr_show(x) for x in lrs) if x]   # bina LR wale bill mein LR No khaali
        lr_txt = ", ".join(lrs) if len(lrs) <= 4 else f"{lrs[0]} ... {lrs[-1]} ({len(lrs)} LR)"
        ry = y0
        for k, v in (("Invoice No.", b.get("inv_no")), ("Dated", fmt_d(b.get("inv_date"))), ("LR No.", lr_txt),
                     ("Buyer's Order No.", b.get("order")), ("Reference No. & Date.", b.get("ref"))):
            KV(XR, ry, k, v, X1 - XR - 6); ry += 10
        y1 = max(ly, ry) + 2
        L(X0, y1, X1, y1); L(XR - 8, 119, XR - 8, y1)

        # ---------- Consignee (neeli patti) ----------
        if b.get("ship_same", True):
            sn, sa, sg, ss_ = b.get("buyer"), b.get("buyer_addr"), b.get("buyer_gstin"), b.get("buyer_state")
        else:
            sn, sa, sg, ss_ = b.get("shipto"), b.get("ship_addr"), b.get("ship_gstin"), b.get("ship_state")
        h2 = 10 + 9.5 + 9 * len(wrap(str(sa or "").upper(), B, 7.2, XR - X0 - 16)[:4]) + (9 if GST_STATES.get(ss_ or "") else 0) + 6
        BAND(y1, y1 + h2)
        party(y1 + 10, "Consignee (Ship to)", sn, sa, sg, ss_, with_gst=False)
        if sg:
            KV(XR, y1 + 10, "GSTIN/UIN", sg, X1 - XR - 6)
        y2 = y1 + h2
        L(X0, y2, X1, y2)

        # ---------- Dispatch ----------
        left = (("Delivery Note", b.get("dn")), ("Delivery Note Date", fmt_d(b.get("dn_date"))), ("Dispatch Doc No.", b.get("disp_doc")),
                ("Dispatched through", b.get("through")))
        right = (("Destination", b.get("dest")), ("Motor Vehicle No.", b.get("vehicle")), ("Bill of Lading/LR-RR No.", b.get("lading")),
                 ("Other References", b.get("other")))
        yy = y2 + 10
        for (k1, v1), (k2, v2) in zip(left, right):
            KV(X0 + 6, yy, k1, v1, XR - X0 - 16); KV(XR, yy, k2, v2, X1 - XR - 6); yy += 10
        y3 = yy
        L(X0, y3, X1, y3)

        # ---------- Bill QR ----------
        QS = 92.0 if len(blines) <= 12 else 64.0   # bahut LR hon to QR chhota, items ko jagah
        XB = X0 + 150          # bank details yahan se (QR ke baju mein)
        XQ = X1 - QS - 12      # QR yahan se
        BAND(y3 + 4, y3 + 19, BLUE, X0 + 1, XB - 6)
        pay = str(cfg("UPI_QR")).strip()
        if pay:   # payment QR (LR wala hi)
            T((X0 + XB) / 2, y3 + 15, "Scan & Pay (UPI)", 8.5, B, "c", col=NAVY)
            try:
                _draw_qr(c, pay, (X0 + XB) / 2 - (QS - 20) / 2, y3 + 23, QS - 20, H)
            except Exception:
                pass
        bank = bank_details()
        bh = 0
        if bank:
            # bank details alag rang mein highlight: halka peela dabba, orange heading, value gehre laal bold
            HL, HEAD, VAL, BS = (1.0, 0.97, 0.84), (0.16, 0.16, 0.74), (0.62, 0.04, 0.10), 7.8
            bw = XQ - XB - 18
            rows = []
            for k, v in bank:
                if k == "Branch":
                    rows.append(("Branch:", None))
                    rows += [(None, ln) for ln in wrap(v.upper(), B, BS, bw)[:4]]
                else:
                    rows.append((k, v.upper() if k != "Bank Name" else v))
            bh = 30 + 10 * len(rows)
            BAND(y3 + 1, y3 + bh - 2, HL, XB + 1, XQ - 7)
            BAND(y3 + 4, y3 + 19, HEAD, XB + 1, XQ - 7)
            T(XB + 6, y3 + 15, "COMPANY'S BANK DETAILS", 9, B, col=(1, 1, 1))
            yb = y3 + 31
            for k, v in rows:
                if v is None:
                    T(XB + 6, yb, k, BS, B, col=NAVY)
                elif k is None:
                    T(XB + 6, yb, v, BS, B, col=VAL)
                else:
                    T(XB + 6, yb, k + ":", BS, B, col=NAVY)
                    kw = stringWidth(k + ":", B, BS) + 4
                    T(XB + 6 + kw, yb, v, BS + (0.6 if k in ("A/c No.", "IFSC Code") else 0), B, col=VAL, maxw=bw - kw)
                yb += 10
            L(XB - 5, y3, XB - 5, y3 + max(QS + 8, bh)); L(XQ - 6, y3, XQ - 6, y3 + max(QS + 8, bh))
        try:
            _draw_qr(c, bill_qr_payload(d, b), X1 - QS + 4, y3 + 13, QS - 14, H)
            T(X1 - QS / 2 - 3, y3 + 9, "Scan to view bill", 6.6, B, "c", col=NAVY)
        except Exception:
            pass
        y4 = y3 + max(QS + 8, bh)

        # ---------- neeche se upar: footer, sign, declaration, remarks/bank, tax, words, total ----------
        FOOT = 830.0
        BAND(FOOT - 12, FOOT); T(W / 2, FOOT - 3.5, "This is a Computer Generated Invoice", 8, B, "c", col=NAVY)
        has_stamp = os.path.exists(STAMP)
        s_top = FOOT - 12 - (74 if has_stamp else 60)
        L(X0, s_top, X1, s_top); L(W / 2, s_top, W / 2, FOOT - 12)
        T(X0 + 6, s_top + 11, "Customer's Seal and Signature", 7.5, B, col=NAVY)
        if has_stamp:
            # rubber stamp: upar company ka naam, neeche Proprietor - beech mein jagah banakar sign Proprietor ke upar
            SW_ = 186.0
            try:
                parts, pw = stamp_parts()
                k_ = SW_ / pw
                sx = X1 - SW_ - 8
                (top, th), (bot, bh_) = parts[0], parts[-1]
                c.drawImage(ImageReader(top), sx, Y(s_top + 5 + th * k_), SW_, th * k_, mask="auto")
                c.drawImage(ImageReader(bot), sx, Y(FOOT - 15), SW_, bh_ * k_, mask="auto")
                g_top, g_bot = s_top + 5 + th * k_, FOOT - 15 - bh_ * k_   # sign ki jagah
            except Exception:
                g_top, g_bot = s_top + 20, FOOT - 30
            if b.get("sign", True) and os.path.exists(SIGN):
                try:
                    c.drawImage(ImageReader(SIGN), X1 - 8 - 120, Y(g_bot - 1), 110, g_bot - g_top - 2, preserveAspectRatio=True, anchor="c", mask="auto")
                except Exception:
                    pass
        else:
            T(X1 - 6, s_top + 11, f"for {COMPANY.upper()}", 7.5, B, "r", maxw=W / 2 - 20, col=ORANGE)
            if b.get("sign", True) and os.path.exists(SIGN):
                try:
                    c.drawImage(ImageReader(SIGN), X1 - 150, Y(FOOT - 24.5), 144, 35, preserveAspectRatio=True, anchor="c", mask="auto")
                except Exception:
                    pass
            T(X1 - 6, FOOT - 15, "Authorised Signatory", 7.5, B, "r", col=NAVY)
        d_top = s_top - 24
        T(X0 + 6, d_top + 9, "Declaration", 7.5, B, col=NAVY)
        T(X0 + 6, d_top + 19, "We declare that this invoice shows the actual price of the services described and that all particulars are true and correct.", 7, B, maxw=X1 - X0 - 12)
        bank = []   # bank details ab QR ke baju mein
        rem = re.sub(r"\s+", " ", str(b.get("remarks", "") or "")).strip()
        rb_h = 0
        if bank or rem:
            rl = wrap(rem.upper(), B, 7, X1 - X0 - 20)[:3] if rem else []
            rb_h = 14 + 9 * max(len(bank), len(rl), 1) + 4
            rb_top = d_top - rb_h
            L(X0, d_top, X1, d_top)
            if rem:
                T(X0 + 6, rb_top + 10, "Remarks", 7.5, B, col=NAVY)
                for k_, ln in enumerate(rl):
                    T(X0 + 6, rb_top + 20 + 9 * k_, ln, 7, B)
            if bank:
                T(XR, rb_top + 10, "Company's Bank Details", 7.5, B, col=NAVY)
                for k_, (k, v) in enumerate(bank):
                    KV(XR, rb_top + 20 + 9 * k_, k, v, X1 - XR - 6, 7)
            d_top = rb_top
        L(X0, d_top, X1, d_top)
        # tax analysis
        tx_top = d_top
        if mode != "NONE":
            th = 13 + 22 + 12 + 12 + 13 + (11 if mode.startswith("RCM") else 0)
            tx_top = d_top - th
            yt = tx_top
            BAND(yt, yt + 13); T(W / 2, yt + 9.5, "Tax Analysis", 8, B, "c", col=NAVY); L(X0, yt + 13, X1, yt + 13)
            yh = yt + 13
            if igst:
                cols = [X0, 300, 380, 430, 505, X1]
                heads = [("HSN/SAC", 0, 1), ("Taxable Value", 1, 2), ("IGST", 2, 4), ("Total Tax Amount", 4, 5)]
            else:
                cols = [X0, 250, 320, 355, 415, 450, 510, X1]
                heads = [("HSN/SAC", 0, 1), ("Taxable Value", 1, 2), ("CGST", 2, 4), ("SGST/UTGST", 4, 6), ("Total Tax Amount", 6, 7)]
            BAND(yh, yh + 22, (0.88, 0.95, 0.98))
            for lab, a_, b_ in heads:
                mid = (cols[a_] + cols[b_]) / 2
                if b_ - a_ == 2:
                    T(mid, yh + 9, lab, 7.3, B, "c", col=NAVY); L(cols[a_], yh + 11, cols[b_], yh + 11)
                    T((cols[a_] + cols[a_ + 1]) / 2, yh + 19, "Rate", 6.8, B, "c", col=NAVY)
                    T((cols[a_ + 1] + cols[b_]) / 2, yh + 19, "Amount", 6.8, B, "c", col=NAVY)
                else:
                    T(mid, yh + 14, lab, 7.3, B, "c", col=NAVY)
            half = round(tax / 2, 2); other = round(tax - half, 2)
            r1, r2 = yh + 22, yh + 34
            L(X0, r1, X1, r1); L(X0, r2, X1, r2); L(X0, r2 + 12, X1, r2 + 12)
            for xv in cols[1:-1]:
                L(xv, yh + (11 if xv in (cols[3],) or (not igst and xv == cols[5]) else 0), xv, r2 + 12)
            T(X0 + 6, r1 + 9, b.get("hsn"), 7.3, B)
            vals = ([inr(taxable), f"{rate:g}%", inr(tax), inr(tax)] if igst else
                    [inr(taxable), f"{rate / 2:g}%", inr(half), f"{rate / 2:g}%", inr(other), inr(tax)])
            for k_, v in enumerate(vals):
                T(cols[k_ + 2] - 4, r1 + 9, v, 7.3, B, "r")
            T(cols[1] - 6, r2 + 9, "Total", 7.5, B, "r")
            tvals = ([inr(taxable), "", inr(tax), inr(tax)] if igst else [inr(taxable), "", inr(half), "", inr(other), inr(tax)])
            for k_, v in enumerate(tvals):
                T(cols[k_ + 2] - 4, r2 + 9, v, 7.5, B, "r")
            yw = r2 + 12
            BAND(yw, yw + 13); L(X0, yw + 13, X1, yw + 13)
            KV(X0 + 6, yw + 9.5, "Tax Amount (in words)", amount_words(tax), X1 - X0 - 12, 7.5)
            if mode.startswith("RCM"):
                T(X0 + 6, yw + 22, "Amount of tax subject to Reverse Charge: Yes", 7.3, B, col=NAVY)
            L(X0, tx_top, X1, tx_top)
        # amount in words
        aw_top = tx_top - 14
        BAND(aw_top, tx_top); L(X0, aw_top, X1, aw_top)
        KV(X0 + 6, aw_top + 10, "Amount Chargeable (in words)", amount_words(grand), X1 - X0 - 60, 7.5)
        T(X1 - 6, aw_top + 10, "E. & O.E", 7.3, "Helvetica-BoldOblique", "r")
        tot_b, tot_t = aw_top, aw_top - 24   # Total line oonchi (bada font)

        # ---------- items ----------
        CX = [X0, 36, 102, 336, 384, 436, 500, X1]
        ih = y4 + 22
        BAND(y4, ih); L(X0, y4, X1, y4); L(X0, ih, X1, ih)
        for k_, (lab, a_) in enumerate((("Sl", 0), ("Bilty No.", 1), ("Description of Services", 2), ("HSN/SAC", 3),
                                         ("Quantity", 4), ("Rate", 5), ("Amount", 6))):
            T((CX[a_] + CX[a_ + 1]) / 2, y4 + 14, lab, 7.5, B, "c", col=NAVY)
        tl = []   # GST total mein judta ho to alag line mein dikhao
        if mode.startswith("FCM") and tax:
            hf = round(tax / 2, 2)
            tl = [(f"IGST {rate:g}%", tax)] if igst else [(f"CGST {rate / 2:g}%", hf), (f"SGST/UTGST {rate / 2:g}%", round(tax - hf, 2))]
        avail = tot_t - ih - 10 - 11 * len(tl)
        for k_, (lab_, v_) in enumerate(tl):
            T(CX[3] - 6, tot_t - 5 - 11 * (len(tl) - 1 - k_), lab_, 8, B, "r"); T(X1 - 5, tot_t - 5 - 11 * (len(tl) - 1 - k_), inr(v_), 8, B, "r")
        pitch = None
        for fs in (8.5, 8, 7.5, 7, 6.5, 6, 5.5):
            lh = fs + 2.5
            wraps = [wrap(str(x.get("descr", "")).upper(), B, fs, CX[3] - CX[2] - 10)[:4] for x in blines]
            need = sum(max(1, len(w)) * lh + 4 for w in wraps)
            if need <= avail:
                break
        if need > avail:
            wraps = [w[:1] for w in wraps]; pitch = avail / max(1, len(blines))
        ly = ih + 6 + fs
        for i_, (x, w) in enumerate(zip(blines, wraps)):
            y_ = ly
            T((CX[0] + CX[1]) / 2, y_, str(i_ + 1), min(fs, 8), B, "c")
            T(CX[1] + 3, y_, lr_show(x.get("lr_no")), min(fs, 8), B, maxw=CX[2] - CX[1] - 5)
            for ln in (w or [""]):
                T(CX[2] + 5, ly, ln, fs, B); ly += lh
            T((CX[3] + CX[4]) / 2, y_, b.get("hsn"), min(fs, 8), B, "c", maxw=CX[4] - CX[3] - 4)
            T((CX[4] + CX[5]) / 2, y_, x.get("qty"), min(fs, 8), B, "c", maxw=CX[5] - CX[4] - 4)
            T((CX[5] + CX[6]) / 2, y_, rate_txt(x), min(fs, 8), B, "c", maxw=CX[6] - CX[5] - 4)
            T(X1 - 5, y_, inr(num(x.get("amount"))), fs, B, "r", maxw=X1 - CX[6] - 8)
            ly += 4
            if pitch:
                ly = y_ + pitch
        L(X0, tot_t, X1, tot_t)
        for xv in CX[1:-1]:
            L(xv, y4, xv, tot_b)
        T(CX[3] - 6, tot_t + 17.5, "TOTAL", 14, B, "r", col=NAVY)
        T((CX[4] + CX[5]) / 2, tot_t + 16.5, qty_total(blines) if len(blines) > 1 else b.get("qty"), 10, B, "c", maxw=CX[5] - CX[4] - 4)
        gs = inr(grand); gsz = 13.5
        while stringWidth(gs, B, gsz) + gsz + 8 > X1 - CX[6] - 6 and gsz > 6:
            gsz -= 0.5
        gw = stringWidth(gs, B, gsz)
        T(X1 - 5, tot_t + 17, gs, gsz, B, "r")
        _rupee(c, X1 - 5 - gw - gsz, Y(tot_t + 17), gsz - 1)

        # bahar ka border
        c.setStrokeColorRGB(*LINE); c.setLineWidth(1.0); c.rect(X0, Y(FOOT), X1 - X0, FOOT - 38)
        c.showPage()
    c.save()
    return fit_a4(buf.getvalue(), landscape=False)   # A4 page par, kinaron se andar

def bill_qr_payload(d, b):
    """App online ho to bill kholne ka link, warna bill ki details ka text."""
    link = doc_link("B", str(d.get("lr_no", "")).strip())
    if link:
        return link
    grand = tax_calc(b)[4]
    rows = [("Invoice", b.get("inv_no")), ("Date", fmt_d(b.get("inv_date"))), ("Party", b.get("buyer")), ("GSTIN", b.get("buyer_gstin")),
            ("LR", (lambda l: ", ".join(l) if len(l) <= 5 else f"{l[0]} ... {l[-1]} ({len(l)} LR)")([x for x in (lr_show(x) for x in (b.get("lrs") or [d.get("lr_no", "")])) if x])),
            ("Truck", b.get("vehicle") if len(b.get("lrs") or []) <= 5 else ""), ("Amount", "Rs " + inr(grand)), ("From", cfg("COMPANY_NAME"))]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

def _draw_qr(c, text, x, ytop, size, H):
    mat = qr_matrix(text); n = len(mat); cq = size / n
    c.setFillColorRGB(1, 1, 1); c.rect(x - 2, H - ytop - size - 2, size + 4, size + 4, stroke=0, fill=1)   # safed patti taaki scan ho
    c.setFillColorRGB(0, 0, 0)
    for r_, row_ in enumerate(mat):
        for k_, v_ in enumerate(row_):
            if v_:
                c.rect(x + k_ * cq, H - (ytop + (r_ + 1) * cq), cq + 0.1, cq + 0.1, stroke=0, fill=1)

def bill_pdf_name(d, b):
    s = re.sub(r"[^A-Za-z0-9 ._-]+", " ", f"Bill {b.get('inv_no', '')} {b.get('buyer', '')}" + (f" LR {d.get('lr_no', '')}" if lr_show(d.get("lr_no")) else ""))
    return re.sub(r"\s+", "_", s.strip())[:120] + ".pdf"

def save_bill_print_cb(d, b):
    if save_bill(d, b):
        st.session_state["do_print_bill"] = True

def save_bill(d, b, auto=False):
    """Bill ko usi LR ke saath save karta hai, aur party ke details yaad rakhta hai."""
    ss = st.session_state
    if not str(b.get("inv_no", "")).strip():
        ss["bmsg"] = ("error", "Invoice No zaroori hai."); return False
    if not str(b.get("buyer", "")).strip():
        ss["bmsg"] = ("error", "Buyer (Bill to) ka naam zaroori hai."); return False
    used = bill_numbers(skip_lr=d["lr_no"])
    if _norm_no(b["inv_no"]) in used:
        ss["bmsg"] = ("error", f"Invoice No {b['inv_no']} pehle se LR {used[_norm_no(b['inv_no'])]} ke bill mein hai. Bill save nahi hua.")
        return False
    try:
        lrs = [x for x in (b.get("lrs") or [d["lr_no"]]) if x]
        prev = ((lr_get(d["lr_no"]) or {}).get("bill") or {}).get("lrs") or []
        for o in lrs[1:]:   # pakka karo ki ye LR kisi aur bill mein na ho
            od = lr_get(o) or {}
            bi = od.get("billed_in") or {}
            if od.get("bill") or (bi and _norm_no(bi.get("lr")) != _norm_no(d["lr_no"])):
                ss["bmsg"] = ("error", f"LR {o} pehle se doosre bill ({(od.get('bill') or bi).get('inv_no')}) mein hai. Bill save nahi hua.")
                return False
        nd = dict(d); nd["bill"] = b; nd["billed_in"] = None
        lr_save(nd)
        for o in lrs[1:]:
            od = lr_get(o)
            if od:
                od = dict(od); od["billed_in"] = {"inv_no": b["inv_no"], "lr": d["lr_no"]}; lr_save(od)
        for o in prev:   # bill se hatai gayi LR ka link hatao
            if o not in lrs and _norm_no(o) != _norm_no(d["lr_no"]):
                od = lr_get(o)
                if od and od.get("billed_in"):
                    od = dict(od); od["billed_in"] = None; lr_save(od)
        bill_party_save(b["buyer"], b.get("buyer_addr", ""), b.get("buyer_gstin", ""), b.get("buyer_state", ""), b.get("tax", "NONE"))
        if not b.get("ship_same", True):
            old = bill_parties().get(_pkey(b.get("shipto", "")), {})
            bill_party_save(b.get("shipto", ""), b.get("ship_addr", ""), b.get("ship_gstin", ""), b.get("ship_state", ""), old.get("tax", "NONE"))
        ss["bmsg"] = ("success", f"Bill {b['inv_no']} " + ("(bina LR)" if is_nolr(d) else f"(LR {', '.join(lrs)})") + " save ho gaya.")
        if is_nolr(d):
            ss["_nolr_next"] = d["lr_no"]; ss.pop("b_nolr_new", None)   # agli baar yahi bill chuna rahe
        return True
    except Exception as e:
        ss["bmsg"] = ("error", f"Bill save nahi hua: {e}")
        return False

def open_bill_cb(lr_no):
    bi = (lr_get(lr_no) or {}).get("billed_in") or {}
    if bi.get("lr"):
        lr_no = bi["lr"]   # ye LR kisi aur LR ke bill mein hai - wahi bill kholo
    st.session_state["bill_lr"] = lr_no
    st.session_state["b_for"] = None
    st.session_state["page"] = "🧾 Bill"

def bill_from_form_cb(d):
    """Naya LR page se: LR save karke uska bill kholo."""
    ss = st.session_state
    if not (_norm_no(d.get("lr_no")) in lr_numbers() and _norm_no(ss.get("edit_lr")) == _norm_no(d.get("lr_no"))):
        if not save_current(d):
            return
    open_bill_cb(d["lr_no"])

def _fill_party(prefix):
    """Party ka naam badla to uske yaad rakhe hue address/GSTIN/tax bhar do."""
    ss = st.session_state
    nm = _pkey(ss.get(f"b_{prefix}", ""))
    p = bill_parties().get(nm)
    if p:
        if p.get("name"):
            ss[f"b_{prefix}" if prefix == "buyer" else "b_shipto"] = p["name"]   # Parties list wala sahi naam
        ss[f"b_{prefix}_addr"] = p.get("addr", ""); ss[f"b_{prefix}_gstin"] = p.get("gstin", "")
        if p.get("state") in GST_STATES:
            ss[f"b_{prefix}_state"] = p["state"]
        if prefix == "buyer" and p.get("tax"):
            ss["b_tax"] = tax_mode(p["tax"])

def _lr_gst_into(prefix, gstin):
    """LR mein bhara GSTIN bill mein lagao (state bhi usi se)."""
    g = str(gstin or "").strip().upper()
    if g:
        ss = st.session_state
        ss[f"b_{prefix}_gstin"] = g
        code = state_of(g)[0]
        if code in GST_STATES:
            ss[f"b_{prefix}_state"] = code

def _bill_to_cb(d):
    ss = st.session_state
    ch = ss.get("b_bill_to")
    if ch == "Consignor":
        ss["b_buyer"] = d.get("consignor", "")
    elif ch == "Consignee":
        ss["b_buyer"] = d.get("consignee", "")
    if ch not in ("Consignor", "Consignee"):   # teesri party: naam khud likhein (ya saved party chunein)
        for k_ in ("b_buyer", "b_buyer_addr", "b_buyer_gstin"):
            ss[k_] = ""
        ss["b_tp_pick"] = None
    _fill_party("buyer")
    if ch in ("Consignor", "Consignee"):
        _lr_gst_into("buyer", d.get(ch.lower() + "_gst"))

def _set_line_state(x):
    ss = st.session_state; k = str(x.get("lr_no", ""))
    ss[f"bl_d_{k}"] = str(x.get("descr", "") or ""); ss[f"bl_q_{k}"] = str(x.get("qty", "") or "")
    ss[f"bl_a_{k}"] = str(x.get("amount", "") or "")
    ss[f"bl_r_{k}"] = str(x.get("rate", "") or "")
    u = str(x.get("runit") or "").upper()
    if u not in RATE_UNITS:
        m = re.search(r"(MT|KG)\b", str(x.get("qty", "")).upper())
        u = m.group(1) if m else "FIXED"
    ss[f"bl_u_{k}"] = u

def _rate_cb(k):
    """Rate / unit / quantity badla to Amount apne aap: Quantity x Rate + LR ke baaki charges."""
    ss = st.session_state
    a = rate_amount(ss.get(f"bl_q_{k}"), ss.get(f"bl_r_{k}"), ss.get(f"bl_u_{k}"))
    if a is not None:
        ss[f"bl_a_{k}"] = _trim(a + lr_extra(lr_get(k) or {})[0])

def _more_cb(d, byno):
    """Bill mein LR jodi/hatayi: nayi LR ki line bharo, dispatch details sab LR se."""
    ss = st.session_state
    lrs = [d["lr_no"]] + [x for x in ss.get("b_more", []) if x in byno]
    for k in lrs:
        if f"bl_d_{k}" not in ss:
            _set_line_state(lr_line(byno[k]))
    uniq = lambda vals: ", ".join(dict.fromkeys(v for v in vals if v))
    ss["b_dn"] = ss["b_disp_doc"] = ", ".join(lrs)
    ss["b_vehicle"] = uniq(byno[k].get("truck", "") for k in lrs)
    ss["b_dest"] = uniq(byno[k].get("to", "") for k in lrs)

def _load_bill_state(d):
    ss = st.session_state
    for k_ in [k_ for k_ in list(ss.keys()) if str(k_).startswith(("bl_d_", "bl_q_", "bl_a_", "bl_r_", "bl_u_", "bl_show_"))]:
        del ss[k_]   # pichhle bill ki lines saaf
    b = dict(bill_defaults(d)); b.update(d.get("bill") or {})
    comp = state_of(cfg("GSTIN"), "27")[0] or "27"
    for k in ("inv_no", "bill_to", "buyer", "shipto", "dn", "disp_doc", "through", "dest", "vehicle",
              "ref", "order", "other", "lading", "descr", "hsn", "qty", "amount", "remarks"):
        ss["b_" + k] = str(b.get(k, "") or "")
    for k, dflt in (("inv_date", dt.date.today()), ("dn_date", None)):
        try:
            ss["b_" + k] = dt.date.fromisoformat(str(b.get(k)))
        except ValueError:
            ss["b_" + k] = dflt or dt.date.today()
    ss["b_ship_same"] = bool(b.get("ship_same", True)); ss["b_sign"] = bool(b.get("sign", True))
    if ss["b_bill_to"] not in ("Consignor", "Consignee", "Doosri party"):
        ss["b_bill_to"] = "Consignor"
    for pre in ("buyer", "ship"):
        src = "buyer" if pre == "buyer" else "ship"
        ss[f"b_{pre}_addr"] = str(b.get(f"{src}_addr", "") or "")
        ss[f"b_{pre}_gstin"] = str(b.get(f"{src}_gstin", "") or "")
        ss[f"b_{pre}_state"] = b.get(f"{src}_state") if b.get(f"{src}_state") in GST_STATES else comp
    ss["b_tax"] = tax_mode(b.get("tax"))
    ls = bill_lines(d, b)
    ss["b_more"] = [str(x.get("lr_no")) for x in ls[1:] if x.get("lr_no")]
    for x in ls:
        _set_line_state(x)
    if not d.get("bill"):   # naya bill: party master se details, GSTIN LR se
        _fill_party("buyer")
        if ss["b_bill_to"] in ("Consignor", "Consignee"):
            _lr_gst_into("buyer", d.get(ss["b_bill_to"].lower() + "_gst"))
        if d.get("gst") in ("5", "18"):   # LR mein GST laga hai to bill mein bhi wahi
            ss["b_tax"] = "FCM" + d["gst"]
        p = bill_parties().get(_pkey(ss["b_shipto"]))
        if p:
            ss["b_ship_addr"] = p.get("addr", ""); ss["b_ship_gstin"] = p.get("gstin", "")
            if p.get("state") in GST_STATES:
                ss["b_ship_state"] = p["state"]
        _lr_gst_into("ship", d.get("consignee_gst"))
    ss["b_for"] = d["lr_no"]

def _gst_state_cb(prefix):
    ss = st.session_state
    g = str(ss.get(f"b_{prefix}_gstin", "")).strip().upper()
    ss[f"b_{prefix}_gstin"] = g
    code = state_of(g)[0]
    if code in GST_STATES:
        ss[f"b_{prefix}_state"] = code

def _tp_pick_cb():
    """Teesri party: saved party chuni to naam/address/GSTIN bhar do."""
    ss = st.session_state
    if ss.get("b_tp_pick"):
        ss["b_buyer"] = ss["b_tp_pick"]; _fill_party("buyer")

def _pn_list():
    try:
        return sorted({(p.get("name") or "").strip() for p in bill_parties().values() if (p.get("name") or "").strip()}, key=str.upper)
    except Exception:
        return []

B_MODE_LR, B_MODE_NOLR = "🚚 LR se bill", "📝 Bina LR ka bill (sirf Invoice)"

def _nolr_new_cb():
    st.session_state["b_nolr_new"] = NOLR_PRE + dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    st.session_state["b_nolr_pick"] = "__new__"; st.session_state["b_for"] = None

def bill_page():
    ss = st.session_state
    try:
        rows_all = lr_all(True)
    except Exception as e:
        st.error(f"Saved LR nahi mil paye: {e}"); return
    nl = {r["lr_no"]: r for r in rows_all if is_nolr(r)}
    if ss.get("bill_lr") in nl:   # Saved Bills se bina LR wala bill khola
        ss["b_mode"] = B_MODE_NOLR; ss["b_nolr_pick"] = ss["bill_lr"]; ss["bill_lr"] = None; ss["b_for"] = None
    st.radio("Bill kaise banayein?", [B_MODE_LR, B_MODE_NOLR], key="b_mode", horizontal=True,
             help="Kuch party ko LR nahi chahiye, sirf invoice - unke liye 'Bina LR ka bill' chunein.")
    if ss.get("b_mode") == B_MODE_NOLR:
        return _nolr_bill_page(nl)
    rows = [r for r in rows_all if not is_nolr(r)]
    if not rows:
        st.info("Pehle LR save karein, phir uska bill yahan banega. Bina LR ka bill banana ho to upar '📝 Bina LR ka bill' chunein."); return
    nos = [r["lr_no"] for r in rows]
    want = ss.get("bill_lr")
    if want in nos:
        ss["b_pick"] = want; ss["bill_lr"] = None
    if ss.get("b_pick") not in nos:
        ss["b_pick"] = nos[0]
    byno = {r["lr_no"]: r for r in rows}
    st.selectbox("Kis LR ka bill?", nos, key="b_pick",
                 format_func=lambda n: f"{n} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {inr(lr_total(byno[n]))}"
                                       + ("  ✅ Bill: " + str(byno[n]['bill'].get('inv_no')) if byno[n].get('bill') else "")
                                       + ("  🔗 Bill: " + str(byno[n]['billed_in'].get('inv_no')) if byno[n].get('billed_in') else ""))
    d = byno[ss["b_pick"]]
    bi = d.get("billed_in") or {}
    if bi.get("lr") in byno:
        st.info(f"LR {d['lr_no']} pehle se bill {bi.get('inv_no')} mein hai (LR {bi['lr']} ke saath).")
        st.button(f"🧾 Bill {bi.get('inv_no')} kholein", type="primary", on_click=open_bill_cb, args=(bi["lr"],))
        return
    _bill_body(d, rows, byno)

def _nolr_bill_page(nl):
    """Bina LR ka bill: party aur lines khud bharein."""
    ss = st.session_state
    opts = ["__new__"] + sorted(nl, key=lambda k: str((nl[k].get("bill") or {}).get("inv_date", "")), reverse=True)
    if ss.get("_nolr_next") in opts:   # abhi save hua bill hi chuna rahe
        ss["b_nolr_pick"] = ss.pop("_nolr_next")
    if ss.get("b_nolr_pick") not in opts:
        ss["b_nolr_pick"] = "__new__"
    if ss["b_nolr_pick"] == "__new__" and not ss.get("b_nolr_new"):
        ss["b_nolr_new"] = NOLR_PRE + dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    def _lab(k):
        if k == "__new__":
            return "➕ Naya bill (bina LR)"
        b_ = nl[k].get("bill") or {}
        return f"{b_.get('inv_no', '')} | {b_.get('buyer', '')} | {b_.get('inv_date', '')}"
    c1, c2 = st.columns([3, 1])
    c1.selectbox("Kaunsa bill?", opts, key="b_nolr_pick", format_func=_lab)
    c2.button("➕ Naya", use_container_width=True, on_click=_nolr_new_cb, key="b_nolr_newbtn")
    k = ss["b_nolr_pick"]
    if k == "__new__":
        d = {kk: "" for kk in KEYS}
        d.update({"lr_no": ss["b_nolr_new"], "no_lr": True, "items": [], "date": str(dt.date.today()), "sign": True})
    else:
        d = nl[k]
    _bill_body(d, [], {d["lr_no"]: d})

def _bill_body(d, rows, byno):
    ss = st.session_state
    nolr = is_nolr(d)
    if ss.get("b_for") != d["lr_no"] or "b_inv_no" not in ss:   # doosre page se laute to bhi bill dobara bharo
        _load_bill_state(d)
    if d.get("bill"):
        st.caption(f"Is LR ka bill {d['bill'].get('inv_no')} pehle se bana hai - badlaav karke dobara save/download kar sakte hain.")
    # kai LR ka ek bill: wahi LR jinka apna bill nahi hai aur jo kisi aur bill mein nahi judi
    def _free(r):
        if r["lr_no"] == d["lr_no"] or r.get("bill"):
            return False
        bi_ = r.get("billed_in") or {}
        return not bi_ or _norm_no(bi_.get("lr")) == _norm_no(d["lr_no"])
    free = [] if nolr else [r["lr_no"] for r in rows if _free(r)]
    ss["b_more"] = [x for x in ss.get("b_more", []) if x in free]
    st.multiselect("➕ Is bill mein aur LR jodein (ek se zyada LR ka ek bill)", free, key="b_more", on_change=_more_cb, args=(d, byno),
                   format_func=lambda n: f"{n} | {fmt_d(byno[n]['date'])} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {inr(lr_total(byno[n]))}")
    lrs = [d["lr_no"]] + list(ss.get("b_more", []))
    for k in lrs:
        if f"bl_d_{k}" not in ss:
            _set_line_state(lr_line(byno[k]))

    c1, c2 = st.columns(2)
    c1.text_input("Invoice No.", key="b_inv_no")
    c2.date_input("Bill Date", key="b_inv_date", format="DD-MM-YYYY")
    used = bill_numbers(skip_lr=d["lr_no"], rows=rows)
    if _norm_no(ss["b_inv_no"]) in used:
        st.warning(f"⚠️ Invoice No {ss['b_inv_no']} pehle se LR {used[_norm_no(ss['b_inv_no'])]} ke bill mein hai! Doosra number daalein.")

    st.markdown("**Buyer (Bill to)**")
    if nolr:
        ss["b_bill_to"] = 'Doosri party'
    else:
        st.radio("Bill kiske naam?", ["Consignor", "Consignee", "Doosri party"], key="b_bill_to", format_func=lambda o: "Teesri party (naam likhein)" if o in ("Doosri party", "Third Party") else o, horizontal=True,
                 on_change=_bill_to_cb, args=(d,))
    if st.session_state.get("b_bill_to") in ("Doosri party", "Third Party") and _pn_list():
        st.selectbox("📋 Saved party chunein (ya neeche naya naam likhein)", _pn_list(), index=None, key="b_tp_pick",
                     placeholder="Naam type karke dhoondhein", on_change=_tp_pick_cb)
    st.text_input("Party ka naam", key="b_buyer", on_change=_fill_party, args=("buyer",))
    st.text_area("Address", key="b_buyer_addr", height=80, placeholder="Address (har line alag)")
    g1, g2 = st.columns(2)
    g1.text_input("GSTIN", key="b_buyer_gstin", on_change=_gst_state_cb, args=("buyer",))
    g2.selectbox("State", list(GST_STATES), key="b_buyer_state", format_func=lambda k: f"{GST_STATES[k]} ({k})")

    st.checkbox("Consignee (Ship to) bhi yahi party hai", key="b_ship_same")
    if not ss["b_ship_same"]:
        st.markdown("**Consignee (Ship to)**")
        st.text_input("Ship to - naam", key="b_shipto", on_change=_fill_party, args=("ship",))
        st.text_area("Ship to - address", key="b_ship_addr", height=80)
        s1, s2 = st.columns(2)
        s1.text_input("Ship to - GSTIN", key="b_ship_gstin", on_change=_gst_state_cb, args=("ship",))
        s2.selectbox("Ship to - State", list(GST_STATES), key="b_ship_state", format_func=lambda k: f"{GST_STATES[k]} ({k})")

    st.markdown(f"**Bill ki lines** ({len(lrs)} LR)")
    for i, k in enumerate(lrs):
        if f"bl_u_{k}" not in ss:
            ss[f"bl_u_{k}"] = "FIXED"
        l0, l2, l4, l5, l3 = st.columns([1.1, 1.2, 1.1, 1.1, 1.3])
        l0.text_input("LR No." if not nolr else "Line", value=k if not nolr else str(i + 1), disabled=True, key=f"bl_show_{k}")
        l2.text_input("Quantity", key=f"bl_q_{k}", on_change=_rate_cb, args=(k,))
        l4.text_input("Rate Rs.", key=f"bl_r_{k}", on_change=_rate_cb, args=(k,), placeholder="jaise 850",
                      help="Rate daalte hi Amount apne aap ban jaata hai (Quantity x Rate). Amount haath se bhi badal sakte hain.")
        l5.selectbox("Rate kis par", list(RATE_UNITS), key=f"bl_u_{k}", format_func=RATE_UNITS.get, on_change=_rate_cb, args=(k,))
        l3.text_input("Amount Rs.", key=f"bl_a_{k}")
        st.text_area(f"Description (LR {k})" if not nolr else "Description (kya kaam / saamaan, kahan se kahan)", key=f"bl_d_{k}", height=72)
        _x = lr_extra(byno[k])
        if _x[0]:
            st.caption(f"Amount mein LR ke baaki charges bhi hain: {_x[1].title()}")
    st.text_input("HSN/SAC", key="b_hsn")
    st.text_input("Remarks (bill par chhapega, na ho to khaali)", key="b_remarks")
    st.radio("GST", list(TAX_OPTS), key="b_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True,
             help="RCM 5%: tax table chhapegi, total mein nahi judega. 5% / 18%: total mein judega. Non GST: tax ka kuch nahi chhapega.")

    with st.expander("Dispatch details (LR se apne aap bhare hain)"):
        e1, e2 = st.columns(2)
        e1.text_input("Delivery Note", key="b_dn"); e2.date_input("Delivery Note Date", key="b_dn_date", format="DD-MM-YYYY")
        e1.text_input("Dispatch Doc No.", key="b_disp_doc"); e2.text_input("Dispatched through", key="b_through")
        e1.text_input("Destination", key="b_dest"); e2.text_input("Motor Vehicle No.", key="b_vehicle")
        e1.text_input("Reference No. & Date", key="b_ref"); e2.text_input("Other References", key="b_other")
        e1.text_input("Buyer's Order No.", key="b_order"); e2.text_input("Bill of Lading/LR-RR No.", key="b_lading")
    st.checkbox("✍️ Stamp + digital signature lagayein", key="b_sign")

    b = {k: ss["b_" + k] for k in ("inv_no", "bill_to", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "ship_same",
                                    "shipto", "ship_addr", "ship_gstin", "ship_state", "dn", "disp_doc", "through", "dest",
                                    "vehicle", "ref", "order", "other", "lading", "hsn", "tax", "sign", "remarks")}
    b["lines"] = [{"lr_no": k, "descr": re.sub(r"\s*\n\s*", " ", str(ss.get(f"bl_d_{k}", ""))).strip(), "qty": str(ss.get(f"bl_q_{k}", "")).strip(),
                   "rate": str(ss.get(f"bl_r_{k}", "")).strip(), "runit": ss.get(f"bl_u_{k}", "FIXED"),
                   "amount": str(ss.get(f"bl_a_{k}", "")).strip()} for k in lrs]
    b["rate"], b["runit"] = b["lines"][0]["rate"], b["lines"][0]["runit"]
    b["lrs"] = lrs
    b["descr"] = b["lines"][0]["descr"]
    b["qty"] = b["lines"][0]["qty"] if len(lrs) == 1 else qty_total(b["lines"])
    tot_ = round(sum(num(x["amount"]) for x in b["lines"]), 2)
    b["amount"] = f"{tot_:g}" if tot_ else ""
    b["inv_no"] = str(b["inv_no"]).strip()
    b["inv_date"] = str(ss["b_inv_date"]); b["dn_date"] = str(ss["b_dn_date"])
    rate, igst, taxable, tax, grand = tax_calc(b)
    msg = f"**Taxable: Rs {inr(taxable)}**"
    if b["tax"] != "NONE":
        msg += f"  |  {'IGST' if igst else 'CGST+SGST'} {rate:g}%: Rs {inr(tax)}" + ("  (RCM - total mein nahi juda)" if b["tax"].startswith("RCM") else "")
    st.write(msg + f"  |  **Bill Total: Rs {inr(grand)}**")

    pdf = make_bill_pdf(d, b)
    k1, k3, k2 = st.columns(3)
    k3.button("💾 Save + 📲 WhatsApp", use_container_width=True, key='dfr1995', on_click=_defer_cb, args=('dfr1995',))
    _run_defer('dfr1995', save_bill_wa_cb, (d, b))
    k1.button("💾 Save + 🧾 Bill PDF", use_container_width=True, type="primary", key='dfr1996', on_click=_defer_cb, args=('dfr1996',))
    _run_defer('dfr1996', save_bill, (d, b, True), dl=(pdf, bill_pdf_name(d, b)))
    k2.button("💾 Save + 🖨️ Print", use_container_width=True, key='dfr1998', on_click=_defer_cb, args=('dfr1998',))
    _run_defer('dfr1998', save_bill_print_cb, (d, b))
    if ss.pop("do_print_bill", False):
        st.caption("Bill save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ Bill Print karein", "pbill", auto=True)
    if "bmsg" in ss:
        kind, txt = ss.pop("bmsg")
        getattr(st, kind)(txt)
    if ss.get("wa_bill_snap") == json.dumps(b, sort_keys=True, default=str):
        wa_panel(pdf, bill_pdf_name(d, b), wa_bill_msg(d, b), bill_numbers_wa(d, b), "bill")
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")


# ---------- PARTIES: naam, GSTIN, address ek baar - LR aur Bill dono mein apne aap ----------
def _pt_load_cb():
    ss = st.session_state
    k = ss.get("pt_pick")
    p = bill_parties().get(k) if k and k != "__new__" else None
    ss["pt_name"] = (p or {}).get("name", ""); ss["pt_gstin"] = (p or {}).get("gstin", "")
    ss["pt_addr"] = (p or {}).get("addr", ""); ss["pt_phone"] = (p or {}).get("phone", ""); ss["pt_tax"] = tax_mode((p or {}).get("tax"))

def _pt_save_cb():
    ss = st.session_state
    nm = str(ss.get("pt_name", "")).strip()
    g = re.sub(r"\s+", "", str(ss.get("pt_gstin", ""))).upper()
    if not nm:
        ss["ptmsg"] = ("error", "Party ka naam zaroori hai."); return
    if g and not GSTIN_RE.match(g):
        ss["ptmsg"] = ("error", f"GSTIN {g} sahi nahi lag raha (15 akshar, jaise 22AAACJ7097D1ZQ)."); return
    old = ss.get("pt_pick")
    try:
        if old and old not in ("__new__", _pkey(nm)):   # naam badla
            bill_party_delete(old)
        code = state_of(g)[0]
        prev = bill_parties().get(_pkey(nm), {})
        bill_party_save(nm, str(ss.get("pt_addr", "")).strip(), g, code if code in GST_STATES else prev.get("state", ""), ss.get("pt_tax", "NONE"), ss.get("pt_phone", ""))
        ss["ptmsg"] = ("success", f"Party '{nm}' save ho gayi. Ab LR aur Bill mein iska GSTIN / address / mobile apne aap aayega.")
        ss["pt_pick"] = _pkey(nm)
    except Exception as e:
        ss["ptmsg"] = ("error", f"Save nahi hua: {e}")

def _pt_del_cb():
    ss = st.session_state
    k = ss.get("pt_pick")
    if k and k != "__new__":
        try:
            bill_party_delete(k); ss["ptmsg"] = ("success", "Party hata di.")
            ss["pt_pick"] = "__new__"; _pt_load_cb()
        except Exception as e:
            ss["ptmsg"] = ("error", f"Nahi hati: {e}")

def parties_page():
    import pandas as pd
    ss = st.session_state
    st.subheader("🏢 Parties (Consignor / Consignee / Bill wali party)")
    st.caption("Party ka naam, GSTIN, mobile aur address yahan ek baar daalein. LR form aur Bill mein naam chunte hi sab apne aap aa jaayega. "
               "LR ya Bill save karne par bhi party yahan apne aap jud jaati hai.")
    try:
        parties = bill_parties()
    except Exception as e:
        st.error(f"Parties nahi mil payi: {e}"); return
    keys = sorted(parties, key=lambda k: parties[k].get("name", k))
    q = st.text_input("🔍 Party dhoondhein", key="pt_q").strip().lower()
    shown = [k for k in keys if not q or q in (parties[k].get("name", "") + " " + parties[k].get("gstin", "")).lower()]
    if shown:
        st.dataframe(pd.DataFrame([{"Party": parties[k].get("name", k), "Phone": parties[k].get("phone", ""), "GSTIN": parties[k].get("gstin", ""),
                                    "State": GST_STATES.get(parties[k].get("state", ""), ""),
                                    "Address": str(parties[k].get("addr", "")).replace("\n", ", "),
                                    "Bill GST": TAX_OPTS.get(tax_mode(parties[k].get("tax")), "")} for k in shown]),
                     hide_index=True, use_container_width=True)
    st.write(f"**{len(keys)} party**")
    opts = ["__new__"] + keys
    if ss.get("pt_pick") not in opts:
        ss["pt_pick"] = "__new__"; _pt_load_cb()
    for k_ in ("pt_name", "pt_gstin", "pt_addr", "pt_phone"):
        ss.setdefault(k_, "")
    ss.setdefault("pt_tax", "NONE")
    st.selectbox("Nayi party jodein ya purani badlein", opts, key="pt_pick", on_change=_pt_load_cb,
                 format_func=lambda k: "➕ Nayi party" if k == "__new__" else f"✏️ {parties[k].get('name', k)}")
    with st.form("pt_form"):
        a, b = st.columns(2)
        a.text_input("Party ka naam", key="pt_name")
        b.text_input("GSTIN", key="pt_gstin", placeholder="na ho to khaali")
        st.text_input("Mobile / WhatsApp number", key="pt_phone", placeholder="10 ank")
        st.text_area("Address (LR aur bill par chhapega)", key="pt_addr", height=80)
        st.radio("Bill mein GST", list(TAX_OPTS), key="pt_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True)
        st.form_submit_button("💾 Party save karein", type="primary", use_container_width=True, on_click=_pt_save_cb)
    if ss.get("pt_pick") not in (None, "__new__"):
        st.button("🗑️ Ye party hatayein", on_click=_pt_del_cb)
    if "ptmsg" in ss:
        kind, txt = ss.pop("ptmsg"); getattr(st, kind)(txt)

# ---------- LR REGISTER (form se entry + software ki LR -> professional Excel) ----------
REG_KEY = "__LR_REGISTER__"

def reg_manual(strict=False):
    try:
        return json.loads(kv_get(REG_KEY) or "[]")
    except Exception:
        if strict:
            raise
        return []

def reg_manual_save(rows):
    kv_set(REG_KEY, json.dumps(rows, ensure_ascii=False))

def reg_rows(include_saved=True):
    """Register ki saari lines: haath se jodi hui + software mein bani LR (ek LR do baar nahi)."""
    out, seen = [], set()
    if include_saved:
        try:
            for x in lr_all():
                out.append({"date": str(x.get("date", "")), "lr_no": x["lr_no"], "consignor": x.get("consignor", ""),
                            "consignee": x.get("consignee", ""), "frm": x.get("frm", ""), "to": x.get("to", ""),
                            "truck": x.get("truck", ""), "src": "Software"})
                seen.add(_norm_no(x["lr_no"]))
        except Exception:
            pass
    for i, m in enumerate(reg_manual()):
        if _norm_no(m.get("lr_no")) in seen:
            continue
        out.append(dict(m, src="Form", idx=i)); seen.add(_norm_no(m.get("lr_no")))
    def k(r):
        try:
            return (dt.date.fromisoformat(r["date"]), r["lr_no"])
        except ValueError:
            return (dt.date.max, r["lr_no"])
    return sorted(out, key=k)

def _xl_wrap_row(ws, r, cols_widths, base=18):
    """Lambe naam (jaise ek se zyada Consignor) agli line mein aa jaayein: wrap + row ki oonchai badhao."""
    import textwrap
    from openpyxl.styles import Alignment
    lines = 1
    for col, w in cols_widths:
        c = ws.cell(r, col)
        txt = str(c.value or "")
        if not txt:
            continue
        c.alignment = Alignment(horizontal=c.alignment.horizontal, vertical="center", wrap_text=True, indent=c.alignment.indent)
        cpl = max(4, int(w * 1.05) - 2)   # Arial 10 mein lagbhag itne akshar ek line mein
        n = sum(max(1, len(textwrap.wrap(part, cpl))) for part in txt.split("\n"))
        lines = max(lines, n)
    ws.row_dimensions[r].height = max(base, 13.5 * lines + 4)

def reg_xlsx(rows, period=""):
    """LR Register ki professional Excel (company naam, address, GSTIN ke saath)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    ORANGE, BLUE, BAND = "E65100", "0D47A1", "F7F9FC"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); ws = wb.active; ws.title = "LR Register"
    HEADS = ["SN", "Date", "LR Number", "Name of Consignor", "Name of Consignee", "From", "To", "Truck Number"]
    KEYS_ = [None, "date", "lr_no", "consignor", "consignee", "frm", "to", "truck"]
    COLS = "ABCDEFGH"; LC = COLS[len(HEADS) - 1]; CENTER = (1, 2, 3, 8)
    for col, w in zip(COLS, (6, 12, 12, 32, 32, 16, 16, 15)):
        ws.column_dimensions[col].width = w
    def band(row, text, size, color, bold=True, fill=None, h=None):
        ws.merge_cells(f"A{row}:{LC}{row}"); c = ws[f"A{row}"]; c.value = text
        c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if fill:
            for col in COLS:
                ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
        if h:
            ws.row_dimensions[row].height = h
    band(1, cfg("COMPANY_NAME", "Transport Company").upper(), 18, ORANGE, h=30)
    band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 10, "333333", bold=False, h=16)
    info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "", cfg("EMAIL")) if x]
    band(3, "     |     ".join(info), 9.5, "333333", bold=False, h=16)
    band(4, "LR REGISTER" + (f"   ({period})" if period else ""), 13, "FFFFFF", fill=BLUE, h=24)
    ws.row_dimensions[5].height = 6
    HDR, FIRST = 6, 7
    for i, h in enumerate(HEADS):
        c = ws.cell(HDR, i + 1, h)
        c.font = F(size=10.5, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor=ORANGE)
        c.alignment = Alignment(horizontal="center", vertical="center"); c.border = box
    ws.row_dimensions[HDR].height = 22
    extra = 50   # aage haath se likhne ke liye khaali lines
    LAST = FIRST + len(rows) + extra - 1
    for n in range(len(rows) + extra):
        r = FIRST + n
        if n < len(rows):
            x = rows[n]
            ws.cell(r, 1, n + 1)
            try:
                ws.cell(r, 2, dt.date.fromisoformat(str(x.get("date"))))
            except ValueError:
                ws.cell(r, 2, str(x.get("date") or ""))
            for col in range(3, len(HEADS) + 1):
                ws.cell(r, col, str(x.get(KEYS_[col - 1]) or ""))
        else:
            ws.cell(r, 1, f'=IF(C{r}="","",MAX($A${FIRST}:A{r - 1})+1)')
        for col in range(1, len(HEADS) + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10)
            c.alignment = Alignment(horizontal="center" if col in CENTER else "left", vertical="center", indent=0 if col in CENTER else 1)
            if n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if col >= 3:
                c.number_format = "@"
        ws.cell(r, 2).number_format = "dd-mm-yyyy"
        ws.row_dimensions[r].height = 18
        if n < len(rows):
            _xl_wrap_row(ws, r, [(4, 32), (5, 32), (6, 16), (7, 16), (8, 15)])
    dv = DataValidation(type="date", operator="greaterThan", formula1="DATE(2000,1,1)", allow_blank=True, showErrorMessage=True,
                        errorTitle="Date galat hai", error="Date dd-mm-yyyy mein likhein, jaise 10-12-2026")
    ws.add_data_validation(dv); dv.add(f"B{FIRST}:B{LAST}")
    ws.freeze_panes = f"A{FIRST}"; ws.auto_filter.ref = f"A{HDR}:{LC}{LAST}"
    ws.print_title_rows = f"{HDR}:{HDR}"; ws.print_area = f"A1:{LC}{LAST}"
    ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0; ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.4; ws.page_margins.top = 0.5; ws.page_margins.bottom = 0.6
    ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
    ws.sheet_view.showGridLines = False
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def _reg_add_cb():
    ss = st.session_state
    no = str(ss.get("rg_lr", "")).strip()
    if not no:
        ss["rgmsg"] = ("error", "LR Number zaroori hai."); return
    if not (str(ss.get("rg_cnor", "")).strip() or str(ss.get("rg_cnee", "")).strip()):
        ss["rgmsg"] = ("error", "Consignor ya Consignee ka naam daalein."); return
    if any(_norm_no(r["lr_no"]) == _norm_no(no) for r in reg_rows(True)):
        ss["rgmsg"] = ("error", f"LR {no} pehle se register mein hai. Dobara nahi joda."); return
    try:
        rows = reg_manual(True)
    except Exception as e:
        ss["rgmsg"] = ("error", f"Register nahi khula, dobara koshish karein: {e}"); return
    rows.append({"date": str(ss["rg_date"]), "lr_no": no, "consignor": str(ss.get("rg_cnor", "")).strip(),
                 "consignee": str(ss.get("rg_cnee", "")).strip(), "frm": str(ss.get("rg_frm", "")).strip(),
                 "to": str(ss.get("rg_place_to", "")).strip(), "truck": str(ss.get("rg_truck", "")).strip().upper()})
    try:
        reg_manual_save(rows)
        ss["rgmsg"] = ("success", f"LR {no} register mein jud gayi.")
        for k in ("rg_lr", "rg_cnor", "rg_cnee", "rg_frm", "rg_place_to", "rg_truck"):
            ss[k] = ""
    except Exception as e:
        ss["rgmsg"] = ("error", f"Save nahi hua: {e}")

def _reg_del_cb(idx):
    rows = reg_manual(True)
    if 0 <= idx < len(rows):
        gone = rows.pop(idx)
        reg_manual_save(rows)
        st.session_state["rgmsg"] = ("success", f"LR {gone.get('lr_no')} register se hata di.")

def register_page():
    ss = st.session_state
    st.subheader("📒 LR Register")
    st.caption("Software mein bani LR apne aap register mein aati hain. Bahar (haath se) bani LR neeche form se jodein.")
    ss.setdefault("rg_date", dt.date.today())
    with st.form("rg_form"):
        a, b = st.columns(2)
        a.date_input("Date", key="rg_date", format="DD-MM-YYYY")
        b.text_input("LR Number", key="rg_lr")
        a.text_input("Name of Consignor", key="rg_cnor")
        b.text_input("Name of Consignee", key="rg_cnee")
        a.text_input("From", key="rg_frm")
        b.text_input("To", key="rg_place_to")
        a.text_input("Truck Number", key="rg_truck")
        st.form_submit_button("➕ Register mein jodein", type="primary", use_container_width=True, on_click=_reg_add_cb)
    if "rgmsg" in ss:
        kind, txt = ss.pop("rgmsg"); getattr(st, kind)(txt)

    rows_all = reg_rows(st.checkbox("Software mein bani LR bhi register mein dikhayein", value=True, key="rg_inc"))
    dates = []
    for r in rows_all:
        try:
            dates.append(dt.date.fromisoformat(r["date"]))
        except ValueError:
            pass
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(dates) if dates else dt.date.today(), format="DD-MM-YYYY", key="rg_from")
    d_to = f2.date_input("Kab tak", value=max(dates + [dt.date.today()]), format="DD-MM-YYYY", key="rg_to")
    def inrange(r):
        try:
            return d_from <= dt.date.fromisoformat(r["date"]) <= d_to
        except ValueError:
            return True
    rows = [r for r in rows_all if inrange(r)]
    st.write(f"**{len(rows)} LR**  ({d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')})")
    if rows:
        import pandas as pd
        st.dataframe(pd.DataFrame([{"SN": i + 1, "Date": fmt_d(r["date"]), "LR Number": r["lr_no"], "Name of Consignor": r["consignor"],
                                    "Name of Consignee": r["consignee"], "From": r.get("frm", ""), "To": r.get("to", ""),
                                    "Truck Number": r["truck"], "Kahan se": r["src"]}
                                   for i, r in enumerate(rows)]), hide_index=True, use_container_width=True)
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}" if rows else ""
    st.download_button("📥 Excel Register download karein", reg_xlsx(rows, period),
                       file_name=f"LR_Register_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary", use_container_width=True)
    manual = [r for r in rows if r["src"] == "Form"]
    if manual:
        with st.expander("🗑️ Form se jodi galat entry hatayein"):
            pick = st.selectbox("Kaunsi entry?", manual, format_func=lambda r: f"{r['lr_no']} | {fmt_d(r['date'])} | {r['consignor']} → {r['consignee']}", key="rg_del")
            st.button("Hatayein", on_click=_reg_del_cb, args=(pick["idx"],))

def _bill_table(df):
    """Saved Bills list: line par click karke bill chunein."""
    st.caption("👇 List mein kisi bhi bill ki line par click karein, neeche uske Edit / PDF / Print button aa jayenge.")
    try:
        ev = st.dataframe(df, hide_index=True, use_container_width=True, on_select="rerun",
                          selection_mode="single-row", key="sb_table")
        return list(ev.selection.rows) if ev is not None else []
    except TypeError:
        st.dataframe(df, hide_index=True, use_container_width=True)
        return []


def _bill_pick_ui(shown, sel):
    """List click ya Bill number se ek bill chunein; kuch na chuna ho to None."""
    j1, _j2 = st.columns([3, 1])
    jn = j1.text_input("Ya Bill number likhein", key="sb_jump", placeholder="Bill number").strip().upper()
    if jn:
        hit = [i for i, r in enumerate(shown) if str((r.get("bill") or {}).get("inv_no", "")).strip().upper() == jn]
        if not hit:
            j1.caption("Ye Bill number list mein nahi mila.")
            return None
        pick = hit[0]
    elif sel and sel[0] < len(shown):
        pick = sel[0]
    else:
        st.info("Upar list mein bill par click karein (ya Bill number likhein).")
        return None
    r_ = shown[pick]; b_ = r_.get("bill") or {}
    st.markdown(f"**Chuna gaya Bill: {b_.get('inv_no', '')}** | {b_.get('buyer', '')} | LR {r_.get('lr_no', '')}")
    return pick


def saved_bills_page():
    ss = st.session_state
    st.subheader("🗂️ Saved Bills")
    try:
        rows = [r for r in lr_all(True) if (r.get("bill") or {}).get("inv_no")]
    except Exception as e:
        st.error(f"Bills nahi mil paye: {e}"); return
    if not rows:
        st.info("Abhi koi bill save nahi hua. LR ka bill '🧾 Bill' section se banayein."); return
    def bdate(r):
        try:
            return dt.date.fromisoformat(str(r["bill"].get("inv_date")))
        except ValueError:
            return None
    q = st.text_input("🔍 Dhoondhein (Invoice No / Party / GSTIN / LR No / Truck)", key="sb_q").strip().lower()
    ds = [x for x in (bdate(r) for r in rows) if x]
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(ds) if ds else dt.date.today(), format="DD-MM-YYYY", key="sb_from")
    d_to = f2.date_input("Kab tak", value=max(ds + [dt.date.today()]), format="DD-MM-YYYY", key="sb_to")
    def keep(r):
        b = r["bill"]; dd = bdate(r)
        if dd and not (d_from <= dd <= d_to):
            return False
        hay = " ".join(str(x) for x in (b.get("inv_no"), b.get("buyer"), b.get("buyer_gstin"), r["lr_no"], " ".join(b.get("lrs") or []), b.get("vehicle"), r.get("truck"))).lower()
        return q in hay if q else True
    shown = sorted([r for r in rows if keep(r)], key=lambda r: (bdate(r) or dt.date.min, str(r["bill"].get("inv_no"))), reverse=True)
    tot_t = tot_g = 0.0
    table = []
    for r in shown:
        b = r["bill"]; rate, igst, taxable, tax, grand = tax_calc(b)
        tot_t += taxable; tot_g += grand
        table.append({"Invoice No": b.get("inv_no"), "Date": fmt_d(b.get("inv_date")), "LR No": "Bina LR" if is_nolr(r) else ", ".join(b.get("lrs") or [r["lr_no"]]),
                      "Party (Bill to)": b.get("buyer"), "GSTIN": b.get("buyer_gstin", ""),
                      "GST": TAX_OPTS.get(tax_mode(b.get("tax")), ""), "Amount": inr(taxable),
                      "Tax": inr(tax) if tax else "", "Bill Total": inr(grand)})
    st.write(f"**{len(shown)} bill**  |  Amount: Rs {inr(tot_t)}  |  Bill Total: Rs {inr(tot_g)}")
    if not shown:
        st.info("In filters mein koi bill nahi mila."); return
    import pandas as pd
    _sel = _bill_table(pd.DataFrame(table))
    idx = _bill_pick_ui(shown, _sel)
    if idx is None:
        return
    r = shown[idx]; b = r["bill"]
    try:
        pdf = make_bill_pdf(r, b)
    except Exception as e:
        st.error(f"Bill PDF nahi bani: {e}"); return
    c1, c2 = st.columns(2)
    c1.button("✏️ Bill kholein / badlein", type="primary", use_container_width=True, on_click=open_bill_cb, args=(r["lr_no"],))
    c2.download_button("📄 Bill PDF download", pdf, file_name=bill_pdf_name(r, b), mime="application/pdf", use_container_width=True)
    p1, p2 = st.columns(2)
    with p1:
        print_button(pdf, f"🖨️ Bill {b.get('inv_no', '')} Print", "sbp")
    with p2:
        try:
            print_button(make_pdf(r), f"🖨️ LR {r['lr_no']} Print", "sbl")
        except Exception:
            pass
    wa_panel(pdf, bill_pdf_name(r, b), wa_bill_msg(r, b), bill_numbers_wa(r, b), "sbill")
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")

# ---------- REPORTS: din-wise / mahine-wise LR report (screen + Excel) ----------
def _lr_date(r):
    try:
        return dt.date.fromisoformat(str(r.get("date")))
    except ValueError:
        return None

def report_data(d_from, d_to):
    rows = []
    for r in lr_all():
        dd = _lr_date(r)
        if dd and d_from <= dd <= d_to:
            rows.append(r)
    return sorted(rows, key=lambda r: (_lr_date(r), str(r["lr_no"])))

def _months(d_from, d_to):
    out, y, m = [], d_from.year, d_from.month
    while (y, m) <= (d_to.year, d_to.month):
        out.append(dt.date(y, m, 1)); m += 1
        if m == 13:
            y, m = y + 1, 1
    return out

def report_xlsx(rows, d_from, d_to):
    """3 sheet: Day-wise, Month-wise (dono formulas se LR Details par), aur LR Details."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    ORANGE, BLUE, BAND, TOT = "E65100", "0D47A1", "F7F9FC", "FFF3E0"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    MONEY = '#,##0.00;-#,##0.00;"-"'; CNT = '0;-0;"-"'
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}"
    wb = Workbook()

    def header(ws, title, ncol, widths):
        cols = [chr(65 + i) for i in range(ncol)]; lc = cols[-1]
        for col, w in zip(cols, widths):
            ws.column_dimensions[col].width = w
        def band(row, text, size, color, bold=True, fill=None, h=None):
            ws.merge_cells(f"A{row}:{lc}{row}"); c = ws[f"A{row}"]; c.value = text
            c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            if fill:
                for col in cols:
                    ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
            if h:
                ws.row_dimensions[row].height = h
        band(1, cfg("COMPANY_NAME", "Transport Company").upper(), 16, ORANGE, h=26)
        band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 9.5, "333333", bold=False, h=15)
        info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "") if x]
        band(3, "     |     ".join(info), 9, "333333", bold=False, h=15)
        band(4, f"{title}   ({period})", 12.5, "FFFFFF", fill=BLUE, h=22)
        ws.row_dimensions[5].height = 6
        ws.sheet_view.showGridLines = False
        ws.page_setup.paperSize = ws.PAPERSIZE_A4; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_options.horizontalCentered = True
        ws.page_margins.left = ws.page_margins.right = 0.4
        ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
        return cols

    def head_row(ws, heads, r=6):
        for i, h in enumerate(heads):
            c = ws.cell(r, i + 1, h); c.font = F(size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=ORANGE); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); c.border = box
        ws.row_dimensions[r].height = 30

    def style_row(ws, r, n, ncol, center=(), fmt=None, total=False):
        for col in range(1, ncol + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10, bold=total)
            c.alignment = Alignment(horizontal="center" if col in center else ("right" if fmt and col in fmt else "left"), vertical="center", indent=0 if (col in center or (fmt and col in fmt)) else 1)
            if total:
                c.fill = PatternFill("solid", fgColor=TOT)
            elif n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if fmt and col in fmt:
                c.number_format = fmt[col]

    # ---- LR Details (pehle bana lete hain, baaki sheet isse formulas lete hain) ----
    det = wb.active; det.title = "LR Details"
    wd = header(det, "LR DETAILS", 13, (6, 11, 11, 26, 26, 13, 13, 13, 11, 10, 13, 13, 13))
    head_row(det, ["SN", "Date", "LR Number", "Consignor", "Consignee", "From", "To", "Truck No.", "Weight", "Freight Type",
                   "LR Total (Rs)", "Advance (Rs)", "Balance (Rs)"])
    FIRST = 7
    for n, r in enumerate(rows):
        i = FIRST + n
        vals = [n + 1, _lr_date(r), str(r["lr_no"]), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""),
                r.get("truck", ""), wtxt(r), r.get("ftype", ""), lr_total(r), num(r.get("advance"))]
        for col, v in enumerate(vals, 1):
            det.cell(i, col, v)
        det.cell(i, 13, f"=K{i}-L{i}")
        style_row(det, i, n, 13, center=(1, 2, 3, 8, 10), fmt={11: MONEY, 12: MONEY, 13: MONEY})
        det.cell(i, 2).number_format = "dd-mm-yyyy"
        _xl_wrap_row(det, i, [(4, 26), (5, 26), (6, 13), (7, 13), (8, 13), (9, 11)])
    last = FIRST + max(len(rows), 1) - 1
    tr = last + 1
    det.cell(tr, 1, "Total"); det.merge_cells(f"A{tr}:J{tr}")
    for col, L in ((11, "K"), (12, "L"), (13, "M")):
        det.cell(tr, col, f"=SUM({L}{FIRST}:{L}{last})")
    style_row(det, tr, 0, 13, center=(1,), fmt={11: MONEY, 12: MONEY, 13: MONEY}, total=True)
    det.freeze_panes = f"A{FIRST}"; det.auto_filter.ref = f"A6:M{last}"; det.print_title_rows = "6:6"
    det.page_setup.orientation = "landscape"
    RNG = lambda col: f"'LR Details'!${col}${FIRST}:${col}${last}"

    # ---- Day-wise ----
    dw = wb.create_sheet("Day-wise", 0)
    header(dw, "DAY-WISE LR REPORT", 7, (6, 13, 12, 10, 16, 16, 16))
    head_row(dw, ["SN", "Date", "Day", "No. of LR", "LR Total (Rs)", "Advance (Rs)", "Balance (Rs)"])
    days = [d_from + dt.timedelta(days=k) for k in range((d_to - d_from).days + 1)]
    for n, day in enumerate(days):
        i = FIRST + n
        dw.cell(i, 1, n + 1); dw.cell(i, 2, day); dw.cell(i, 3, day.strftime("%A"))
        dw.cell(i, 4, f"=COUNTIFS({RNG('B')},B{i})")
        dw.cell(i, 5, f"=SUMIFS({RNG('K')},{RNG('B')},B{i})")
        dw.cell(i, 6, f"=SUMIFS({RNG('L')},{RNG('B')},B{i})")
        dw.cell(i, 7, f"=E{i}-F{i}")
        style_row(dw, i, n, 7, center=(1, 2, 3, 4), fmt={4: CNT, 5: MONEY, 6: MONEY, 7: MONEY})
        dw.cell(i, 2).number_format = "dd-mm-yyyy"
    dl = FIRST + len(days) - 1; t = dl + 1
    dw.cell(t, 1, "Total"); dw.merge_cells(f"A{t}:C{t}")
    for col, L in ((4, "D"), (5, "E"), (6, "F"), (7, "G")):
        dw.cell(t, col, f"=SUM({L}{FIRST}:{L}{dl})")
    style_row(dw, t, 0, 7, center=(1, 4), fmt={4: CNT, 5: MONEY, 6: MONEY, 7: MONEY}, total=True)
    dw.freeze_panes = f"A{FIRST}"; dw.print_title_rows = "6:6"; dw.page_setup.orientation = "portrait"

    # ---- Month-wise ----
    mw = wb.create_sheet("Month-wise", 1)
    header(mw, "MONTH-WISE LR REPORT", 6, (6, 16, 10, 17, 17, 17))
    head_row(mw, ["SN", "Month", "No. of LR", "LR Total (Rs)", "Advance (Rs)", "Balance (Rs)"])
    months = _months(d_from, d_to)
    for n, m1 in enumerate(months):
        i = FIRST + n
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        lo, hi = max(m1, d_from), min(nxt - dt.timedelta(days=1), d_to)
        mw.cell(i, 1, n + 1); mw.cell(i, 2, m1.strftime("%B %Y"))
        cond = f'{RNG("B")},">="&DATE({lo.year},{lo.month},{lo.day}),{RNG("B")},"<="&DATE({hi.year},{hi.month},{hi.day})'
        mw.cell(i, 3, f"=COUNTIFS({cond})")
        mw.cell(i, 4, f"=SUMIFS({RNG('K')},{cond})")
        mw.cell(i, 5, f"=SUMIFS({RNG('L')},{cond})")
        mw.cell(i, 6, f"=D{i}-E{i}")
        style_row(mw, i, n, 6, center=(1, 2, 3), fmt={3: CNT, 4: MONEY, 5: MONEY, 6: MONEY})
    ml = FIRST + len(months) - 1; t = ml + 1
    mw.cell(t, 1, "Total"); mw.merge_cells(f"A{t}:B{t}")
    for col, L in ((3, "C"), (4, "D"), (5, "E"), (6, "F")):
        mw.cell(t, col, f"=SUM({L}{FIRST}:{L}{ml})")
    style_row(mw, t, 0, 6, center=(1, 3), fmt={3: CNT, 4: MONEY, 5: MONEY, 6: MONEY}, total=True)
    mw.freeze_panes = f"A{FIRST}"; mw.page_setup.orientation = "portrait"
    wb.active = 0
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def reports_page():
    import pandas as pd
    st.subheader("📊 LR Reports")
    today = dt.date.today()
    fy0 = today.year if today.month >= 4 else today.year - 1
    mode = st.radio("Kis samay ki report?", ["Is mahina", "Mahina chunein", "Financial year", "Apni dates"], horizontal=True, key="rp_mode")
    if mode == "Is mahina":
        d_from, d_to = today.replace(day=1), today
    elif mode == "Mahina chunein":
        opts = []
        y, m = today.year, today.month
        for _ in range(24):
            opts.append(dt.date(y, m, 1)); m -= 1
            if m == 0:
                y, m = y - 1, 12
        m1 = st.selectbox("Mahina", opts, format_func=lambda x: x.strftime("%B %Y"), key="rp_month")
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        d_from, d_to = m1, min(nxt - dt.timedelta(days=1), today) if m1 <= today else nxt - dt.timedelta(days=1)
    elif mode == "Financial year":
        fy = st.selectbox("Financial year", [fy0 - k for k in range(5)], format_func=lambda y: f"{y}-{str(y + 1)[2:]} (Apr {y} - Mar {y + 1})", key="rp_fy")
        d_from, d_to = dt.date(fy, 4, 1), min(dt.date(fy + 1, 3, 31), today)
    else:
        c1, c2 = st.columns(2)
        d_from = c1.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key="rp_from")
        d_to = c2.date_input("Kab tak", value=today, format="DD-MM-YYYY", key="rp_to")
        if d_to < d_from:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return
    try:
        rows = report_data(d_from, d_to)
    except Exception as e:
        st.error(f"LR nahi mil paye: {e}"); return
    fr = sum(lr_total(r) for r in rows); adv = sum(num(r.get("advance")) for r in rows)
    st.caption(f"{d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')}")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Kul LR", len(rows)); k2.metric("LR Total", f"₹ {inr(fr)}"); k3.metric("Advance", f"₹ {inr(adv)}"); k4.metric("Balance", f"₹ {inr(fr - adv)}")
    if not rows:
        st.info("Is samay mein koi LR nahi bani.")
    t1, t2, t3 = st.tabs(["📅 Day-wise", "🗓️ Month-wise", "📄 LR list"])
    with t1:
        by = {}
        for r in rows:
            g = by.setdefault(_lr_date(r), [0, 0.0, 0.0]); g[0] += 1; g[1] += lr_total(r); g[2] += num(r.get("advance"))
        st.dataframe(pd.DataFrame([{"Date": dd.strftime("%d-%m-%Y"), "Day": dd.strftime("%A"), "No. of LR": v[0],
                                    "LR Total": inr(v[1]), "Advance": inr(v[2]), "Balance": inr(v[1] - v[2])}
                                   for dd, v in sorted(by.items())]), hide_index=True, use_container_width=True)
        st.caption("Screen par sirf LR wale din. Excel mein poore samay ka har din aata hai.")
    with t2:
        bm = {}
        for r in rows:
            k = _lr_date(r).replace(day=1); g = bm.setdefault(k, [0, 0.0, 0.0]); g[0] += 1; g[1] += lr_total(r); g[2] += num(r.get("advance"))
        st.dataframe(pd.DataFrame([{"Month": k.strftime("%B %Y"), "No. of LR": v[0], "LR Total": inr(v[1]), "Advance": inr(v[2]),
                                    "Balance": inr(v[1] - v[2])} for k, v in sorted(bm.items())]), hide_index=True, use_container_width=True)
    with t3:
        st.dataframe(pd.DataFrame([{"Date": _lr_date(r).strftime("%d-%m-%Y"), "LR No": r["lr_no"], "Consignor": r.get("consignor", ""),
                                    "Consignee": r.get("consignee", ""), "From": r.get("frm", ""), "To": r.get("to", ""),
                                    "Truck": r.get("truck", ""), "LR Total": inr(lr_total(r))} for r in rows]),
                     hide_index=True, use_container_width=True)
    st.download_button("📥 Excel Report download karein (Day-wise + Month-wise + LR Details)", report_xlsx(rows, d_from, d_to),
                       file_name=f"LR_Report_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary", use_container_width=True)

# ---------- naye hisse: Laxmi LR helpers, WhatsApp (bina API), Truck Report ----------
WA_HTML = """
<style>
 body{margin:0;font-family:"Source Sans Pro",system-ui,sans-serif}
 button{width:100%;min-height:42px;border-radius:8px;border:1px solid #1da851;background:#fff;color:#128c4a;font-size:15px;font-weight:600;cursor:pointer;margin:0 0 6px;padding:6px 8px}
 button.g{background:#1fa855;color:#fff}
 button:disabled{opacity:.55}
 p{margin:4px 2px;font-size:13px;line-height:1.35;color:#777}
</style>
<div id="box"></div><p id="info" role="status"></p>
<script>
const B64="__B64__", NAME=__NAME__, MSG=__MSG__, NUMS=__NUMS__;
const box=document.getElementById("box"), info=document.getElementById("info");
const bin=atob(B64), arr=new Uint8Array(bin.length); for(let i=0;i<bin.length;i++) arr[i]=bin.charCodeAt(i);
const file=new File([arr], NAME, {type:"application/pdf"});
const mobile=/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) || (navigator.maxTouchPoints>1 && /Macintosh/.test(navigator.userAgent));
const NV=[navigator]; try{ if(window.parent!==window) NV.push(window.parent.navigator); }catch(e){}
function ok(n){ try{ return !!(n.canShare && n.canShare({files:[file]})); }catch(e){ return false; } }
const SH=NV.filter(ok), can=SH.length>0;
function btn(text, cls, fn){ const b=document.createElement("button"); b.textContent=text; if(cls) b.className=cls; b.onclick=()=>fn(b); box.appendChild(b); return b; }
function save(){ const a=document.createElement("a"); a.href=URL.createObjectURL(file); a.download=NAME; document.body.appendChild(a); a.click(); a.remove(); }
function chat(n){ window.open("https://wa.me/"+n+"?text="+encodeURIComponent(MSG), "_blank"); }
async function share(b){
  b.disabled=true;
  let err=null;
  for(const n of SH){ try{ await n.share({files:[file], text:MSG}); err=null; break; }catch(e){ err=e; if(e.name==="AbortError") break; } }
  if(!err) info.textContent="PDF WhatsApp ko de di gayi.";
  else if(err.name==="AbortError") info.textContent="Bhejna rok diya gaya. Dobara bhejne ke liye hara button dabayein.";
  else { save(); info.textContent="Is browser ne seedha bhejna roka. PDF download ho gayi - WhatsApp mein 📎 > Document se laga dein."; }
  b.disabled=false;
}
if(mobile && can){
  btn("📲 PDF WhatsApp par bhejein","g",share);
  NUMS.forEach(n=>btn("💬 "+n[0]+" "+n[1].slice(-10)+" - sirf message","",()=>chat(n[1])));
  info.textContent="Hara button dabayein > WhatsApp chunein > party chunein > Send. PDF saath mein jaati hai.";
}else{
  (NUMS.length?NUMS:[["Chat WhatsApp mein chunein",""]]).forEach(n=>btn("🟢 "+n[0]+" "+n[1].slice(-10)+" - PDF + WhatsApp","g",()=>{
    save(); setTimeout(()=>chat(n[1]),400);
    info.textContent="PDF download ho gayi aur WhatsApp chat khul gayi. Download hui PDF ko pakadkar chat mein chhod dein (ya 📎 > Document), phir Send.";
  }));
  if(can) btn("📤 Share (Windows / Mac ka share menu)","",share);
  info.textContent=mobile?"Phone se PDF seedha bhejne ke liye software ko online (https) link se kholein. Yahan PDF download hogi aur chat khulegi, phir 📎 > Document se PDF lagayein.":"Button dabate hi PDF download hogi aur us number ki WhatsApp chat khulegi. PDF ko chat mein chhod kar Send karein.";
}
</script>"""

@st.cache_data(ttl=60, show_spinner=False)
def truck_names():
    """Truck No. dropdown ke liye purani gaadiyan."""
    try:
        return sorted({truck_key(x.get("truck")) for x in lr_all()} - {""})
    except Exception:
        return []


def truck_key(x):
    """'mh 43-ab 1234' aur 'MH43AB1234' ek hi gaadi hai."""
    return re.sub(r"[^A-Z0-9]", "", str(x or "").upper())


def wt_kg(d):
    """Actual weight KG mein (truck report ke jod ke liye). Na nikle to None."""
    t = wtxt(d)
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    if not m:
        return None
    return float(m.group(0).replace(",", "")) * (1000 if re.search(r"\bMT\b", t.upper()) else 1)


def kg_txt(x):
    return f"{x:,.3f}".rstrip("0").rstrip(".") + " KG"


def lr_sub(d):
    """Freight + saare charges (GST se pehle)."""
    return round(sum(num(d.get(k)) for k, _l in CHARGES), 2)


def lr_tax(d):
    """(har hisse ka %, SGST, CGST)"""
    r = num(d.get("gst"))
    tax = round(lr_sub(d) * r / 100 + 1e-9, 2)
    a = round(tax / 2 + 1e-9, 2)
    return r / 2, a, round(tax - a, 2)


def lr_total(d):
    _r, a, b = lr_tax(d)
    return round(lr_sub(d) + a + b, 2)


def _trim(x):
    return f"{float(x or 0):.2f}".rstrip("0").rstrip(".")


def dmy(x, sep="/"):
    try:
        return dt.date.fromisoformat(str(x)).strftime(f"%d{sep}%m{sep}%Y")
    except ValueError:
        return str(x or "")


@st.cache_data(ttl=3600, show_spinner=False)
def _auto_secret():
    v = kv_get("__QR_SECRET__")   # fail ho to error - naya secret kabhi purane ke upar nahi
    if not v:
        import secrets
        v = secrets.token_hex(24); kv_set("__QR_SECRET__", v)
    return v


def _doc_sig(kind, ident):
    return hmac.new(_qr_secret(), f"{kind}|{ident}".encode("utf-8"), hashlib.sha256).hexdigest()[:20]


def doc_link(kind, ident):
    """LR (L) / Bill (B) / Truck report (T) ka online link. App online + Supabase ho tabhi, warna ''."""
    from urllib.parse import quote
    base = str(cfg("APP_URL")).strip().rstrip("/")
    if not base or not _sb():
        return ""
    if not base.startswith("http"):
        base = "https://" + base
    try:
        return f"{base}/?k={kind}&n={quote(ident, safe='')}&s={_doc_sig(kind, ident)}"
    except Exception:
        return ""


def rs_words(x):
    v = round(float(x or 0) + 1e-9, 2)
    r = int(v); p = int(round((v - r) * 100))
    return f"{words_in(r)} Rupees, {words_in(p)} Paise Only"


def _is_local_windows():
    """Software isi Windows laptop par chal raha hai (doosre phone/laptop se nahi khola)?"""
    try:
        host = str(st.context.headers.get("Host", "")).split(":")[0].lower()
    except Exception:
        return False
    return os.name == "nt" and host in ("localhost", "127.0.0.1")


def wa_local(pdf, fname, phone, msg, key):
    """Laptop: PDF ko file ki tarah copy karo aur WhatsApp mein usi number ki chat kholo. Bas Ctrl+V aur Enter."""
    import subprocess, webbrowser
    from urllib.parse import quote
    ss = st.session_state
    try:
        folder = os.path.join(os.path.dirname(DB), "PDF_Files"); os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, fname)
        with open(path, "wb") as f:
            f.write(pdf)
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", "Set-Clipboard -LiteralPath $env:LR_PDF"],
                           env=dict(os.environ, LR_PDF=path), capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise RuntimeError((r.stderr or "clipboard").strip()[:200])
        q = (f"phone={phone}&" if phone else "") + "text=" + quote(msg)
        try:
            os.startfile("whatsapp://send?" + q)
        except OSError:   # WhatsApp Desktop nahi hai -> WhatsApp Web
            webbrowser.open("https://web.whatsapp.com/send?" + q)
        ss["wamsg_" + key] = ("success", "WhatsApp khul raha hai aur PDF copy ho chuki hai. Chat mein **Ctrl+V** dabayein, phir **Enter**.")
    except Exception as e:
        ss["wamsg_" + key] = ("error", f"PDF copy nahi hui ({e}). Neeche wale hare button se bhejein.")


def wa_panel(pdf, fname, msg, numbers, key):
    """WhatsApp par PDF - bina API key. Phone: PDF seedha WhatsApp mein. Laptop: chat khulti hai, PDF Ctrl+V / drag se."""
    import streamlit.components.v1 as components
    ss = st.session_state
    st.markdown("**📲 WhatsApp par bhejein**")
    extra = st.text_input("Kisi aur number par bhejna ho to yahan likhein", key="wax_" + key, placeholder="10 ank ka mobile number")
    nums, seen = [], set()
    for lab, raw in list(numbers) + [("Ye number", extra)]:
        n = wa_number(raw)
        if n and n not in seen:
            seen.add(n); nums.append([lab, n])
    if extra.strip() and not wa_number(extra):
        st.caption("⚠️ Number sahi nahi lag raha - 10 ank ka mobile number likhein.")
    if _is_local_windows():
        cols = st.columns(max(1, min(3, len(nums) or 1)))
        for i, (lab, n) in enumerate(nums or [["Chat WhatsApp mein chunein", ""]]):
            cols[i % len(cols)].button(f"🟢 {lab} {n[-10:]}".strip(), key=f"wal_{key}_{i}", use_container_width=True, type="primary",
                                       on_click=wa_local, args=(pdf, fname, n, msg, key))
        if "wamsg_" + key in ss:
            k_, t_ = ss.pop("wamsg_" + key); getattr(st, k_)(t_)
        else:
            st.caption("Button dabate hi us number ki WhatsApp chat khulegi aur PDF copy ho jaayegi: chat mein Ctrl+V, phir Enter.")
        return
    J = lambda x: json.dumps(x, ensure_ascii=False).replace("<", "\\u003c")
    html_ = WA_HTML.replace("__B64__", base64.b64encode(pdf).decode()).replace("__NAME__", J(fname)).replace("__MSG__", J(msg)).replace("__NUMS__", J(nums))
    components.html(html_, height=122 + 48 * max(1, len(nums)))


def wa_lr_msg(d):
    goods = ", ".join(" ".join(x for x in (it["packages"], it["packing"], it["descr"]) if x) for it in (d.get("items") or []))
    link = doc_link("L", str(d.get("lr_no", "")).strip())
    rows = [f"*{cfg('COMPANY_NAME')}*", f"LR / Docket No: {d['lr_no']}", f"Date: {dmy(d['date'])}", f"{d['frm']} se {d['to']}" if d["frm"] or d["to"] else "",
            f"Consignor: {d['consignor']}", f"Consignee: {d['consignee']}", f"Truck No: {d['truck']}" if d["truck"] else "",
            f"Maal: {goods[:200]}" if goods else "", f"Weight: {wtxt(d)}" if wtxt(d) else "", f"LR PDF: {link}" if link else ""]
    return "\n".join(x for x in rows if x)


def wa_bill_msg(d, b):
    link = doc_link("B", str(d.get("lr_no", "")).strip())
    lrs = b.get("lrs") or [d["lr_no"]]
    rows = [f"*{cfg('COMPANY_NAME')}*", f"Invoice No: {b.get('inv_no')}", f"Date: {dmy(b.get('inv_date'))}", f"Party: {b.get('buyer')}",
            f"LR No: {', '.join(lrs) if len(lrs) <= 6 else str(len(lrs)) + ' LR'}", f"Total: Rs {inr(tax_calc(b)[4])}", f"Invoice PDF: {link}" if link else ""]
    return "\n".join(rows[:-1] + ([rows[-1]] if rows[-1] else []))


def lr_numbers_wa(d):
    pm = gst_master("phone")
    return [(lab, d.get(k + "_ph") or pm.get(_pkey(d.get(k)), "")) for lab, k in (("Consignor", "consignor"), ("Consignee", "consignee"))] + [("Driver", d.get("driver_ph"))]


def bill_numbers_wa(d, b):
    pm = gst_master("phone")
    return [("Bill party", pm.get(_pkey(b.get("buyer")), ""))] + lr_numbers_wa(d)[:2]


def save_wa_cb(d):
    """Save + WhatsApp: pehle LR save, phir WhatsApp ke button khulte hain."""
    if save_current(d):
        st.session_state["wa_lr_snap"] = json.dumps(lr_pack(d), sort_keys=True, default=str)


def save_bill_wa_cb(d, b):
    if save_bill(d, b):
        st.session_state["wa_bill_snap"] = json.dumps(b, sort_keys=True, default=str)


def lr_extra(d):
    """Freight ke alawa charges: (jod, 'DOCKET 100, LOADING 200')"""
    xs = [(lab.rsplit(" ", 1)[0].upper(), num(d.get(k))) for k, lab in CHARGES if k != "freight" and num(d.get(k))]
    return round(sum(v for _l, v in xs), 2), ", ".join(f"{l} {_trim(v)}" for l, v in xs)


def truck_rows(truck, dates=None, d_from=None, d_to=None):
    """Us truck ki LR (dates = chuni hui loading dates, ya d_from-d_to)."""
    out = []
    for r in lr_all():
        dd = _lr_date(r)
        if truck_key(r.get("truck")) != truck_key(truck):
            continue
        if dates is not None and str(r.get("date")) not in dates:
            continue
        if d_from and (not dd or not (d_from <= dd <= d_to)):
            continue
        out.append(r)
    return sorted(out, key=lambda r: (str(r.get("date")), str(r["lr_no"])))


def truck_totals(rows):
    """Packages, weight aur freight type ke jod; jinka number nahi nikla unki ginti alag."""
    pk = 0.0; pk_bad = wt_bad = 0; wt = 0.0; by = {}; dest = {}
    for r in rows:
        p = 0.0
        for it in r.get("items") or []:
            m = re.match(r"\s*(\d[\d,]*(?:\.\d+)?)", str(it.get("packages", "")))
            if m:
                p += float(m.group(1).replace(",", ""))
        pk_bad += not p; pk += p
        w = wt_kg(r); wt_bad += w is None; wt += w or 0
        t = by.setdefault(r.get("ftype") or "-", [0, 0.0]); t[0] += 1; t[1] = round(t[1] + lr_total(r), 2)
        g = dest.setdefault((r.get("to") or "-").strip().upper(), [0, 0.0, 0.0]); g[0] += 1; g[1] += p; g[2] += w or 0
    return {"pk": pk, "pk_bad": pk_bad, "wt": wt, "wt_bad": wt_bad, "by": by, "dest": dest, "total": round(sum(v[1] for v in by.values()), 2)}


def truck_goods(r):
    its = r.get("items") or []
    return "; ".join((f"{it['packages']} {it['packing']} - ".replace("  ", " ") if len(its) > 1 else "") + (it["descr"] or it["packing"]) for it in its)


def truck_driver(rows):
    uniq = lambda k: ", ".join(dict.fromkeys(str(r.get(k)).strip() for r in rows if str(r.get(k) or "").strip()))
    return uniq("driver"), uniq("driver_ph")


def make_truck_pdf(truck, rows, amt=True):
    """Truck Loading Report - A4 aadi, ek line = ek LR, neeche jod aur jagah-wise maal."""
    from xml.sax.saxutils import escape
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, KeepTogether
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib import colors
    BL, RED, BAND = colors.Color(40 / 255, 40 / 255, 188 / 255), colors.Color(.80, .10, .10), colors.Color(.93, .93, .99)
    W, H = 842.0, 595.0; M = 22.0
    P = lambda s, sz=7.6, f="Helvetica", al=0, col=colors.black: Paragraph(escape(str(s or "")), ParagraphStyle("p", fontName=f, fontSize=sz, leading=sz + 1.9, alignment=al, textColor=col))
    B = "Helvetica-Bold"; t = truck_totals(rows); drv, dph = truck_driver(rows)
    ds = sorted({str(r.get("date")) for r in rows})
    period = dmy(ds[0], "-") + (f" se {dmy(ds[-1], '-')}" if len(ds) > 1 else "") if ds else ""
    def head(c, doc):
        c.saveState()
        if os.path.exists(LOGO):
            c.drawImage(LOGO, M, H - 74, 84, 56, preserveAspectRatio=True, anchor="c", mask="auto")
        c.setFillColor(RED); c.setFont(B, 19); c.drawCentredString(W / 2, H - 36, cfg("COMPANY_NAME").upper())
        c.setFillColor(colors.black); c.setFont("Helvetica", 7.8)
        c.drawCentredString(W / 2, H - 48, re.sub(r"\s*\n\s*", ", ", cfg("COMPANY_ADDRESS")))
        c.drawCentredString(W / 2, H - 58, f"Mob: {cfg('MOBILES')}   |   GSTIN: {cfg('GSTIN')}")
        c.setFillColor(BL); c.rect(M, H - 94, W - 2 * M, 16, stroke=0, fill=1)
        c.setFillColor(colors.white); c.setFont(B, 10); c.drawCentredString(W / 2, H - 89.5, "TRUCK LOADING REPORT")
        c.setFillColor(colors.black); c.setFont(B, 9.5)
        c.drawString(M, H - 108, f"Truck No: {truck}"); c.drawCentredString(W / 2, H - 108, f"Loading Date: {period}")
        x = "   ".join(z for z in (f"Driver: {drv}" if drv else "", f"Mob: {dph}" if dph else "") if z)
        c.setFont(B, 8.5); c.drawRightString(W - M, H - 108, x[:70])
        c.setFont("Helvetica", 7); c.drawString(M, 14, f"Banaya: {dt.datetime.now().strftime('%d-%m-%Y')}"); c.drawRightString(W - M, 14, f"Page {doc.page}")
        c.restoreState()
    heads = ["SN", "Docket No.", "Date", "Consignor", "Consignee", "From", "To", "Pkg", "Packing", "Said to Contain", "Weight", "Type"] + (["Amount"] if amt else [])
    wd = [20, 84, 48, 102, 102, 56, 56, 28, 52, 108, 50, 36] + ([56] if amt else [])
    k = (W - 2 * M) / sum(wd); wd = [x * k for x in wd]
    data = [[P(h, 7.8, B, 1, colors.white) for h in heads]]
    for i, r in enumerate(rows):
        pk, packing, _d = items_summary(r.get("items") or [])
        row = [P(i + 1, al=1), P(r["lr_no"], f=B), P(dmy(r.get("date"), "-"), al=1), P(r.get("consignor")), P(r.get("consignee")), P(r.get("frm")), P(r.get("to"), f=B),
               P(pk, f=B, al=1), P(packing), P(truck_goods(r)), P(wtxt(r), al=2), P(r.get("ftype"), al=1)]
        data.append(row + ([P(inr(lr_total(r)), al=2)] if amt else []))
    tot = [P(f"TOTAL: {len(rows)} LR", 8.4, B)] + [""] * 6 + [P(f"{t['pk']:g}", 8.4, B, 1), "", "", P(kg_txt(t["wt"]), 8, B, 2), ""] + ([P(inr(t["total"]), 8.2, B, 2)] if amt else [])
    data.append(tot)
    tb = Table(data, colWidths=wd, repeatRows=1)
    tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), BL), ("GRID", (0, 0), (-1, -1), 0.4, colors.Color(.6, .6, .75)), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                            ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, BAND]), ("BACKGROUND", (0, -1), (-1, -1), colors.Color(1, .95, .85)),
                            ("SPAN", (0, -1), (6, -1)), ("LEFTPADDING", (0, 0), (-1, -1), 2.5), ("RIGHTPADDING", (0, 0), (-1, -1), 2.5),
                            ("TOPPADDING", (0, 0), (-1, -1), 2.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.8)]))
    def mini(hd, body, w):
        x = Table([[P(h, 7.6, B, 1, colors.white) for h in hd]] + body, colWidths=w, hAlign="LEFT")
        x.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), BL), ("GRID", (0, 0), (-1, -1), 0.4, colors.Color(.6, .6, .75)), ("TOPPADDING", (0, 0), (-1, -1), 1.8), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.4)]))
        return x
    a = mini(["Kahan utarna hai (To)", "LR", "Pkg", "Weight"], [[P(k_), P(v[0], al=1), P(f"{v[1]:g}", al=1), P(kg_txt(v[2]), al=2)] for k_, v in sorted(t["dest"].items())], [150, 32, 40, 70])
    b = mini(["Freight", "LR"] + (["Amount"] if amt else []), [[P(k_), P(v[0], al=1)] + ([P(inr(v[1]), al=2)] if amt else []) for k_, v in sorted(t["by"].items())], [60, 32] + ([80] if amt else []))
    notes = [x for x in (f"{t['pk_bad']} LR mein package number nahi hai - jod mein nahi juda." if t["pk_bad"] else "", f"{t['wt_bad']} LR mein weight nahi hai - jod mein nahi juda." if t["wt_bad"] else "") if x]
    side = Table([[a, b]], colWidths=[310, W - 2 * M - 310], style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]) if len(t["dest"]) <= 14 else None
    sg = Table([[P("Loading karne wale ke sign", 8, B), P("Driver ke sign", 8, B, 1), P(f"For, {cfg('COMPANY_NAME').upper()}", 8, B, 2)]], colWidths=[(W - 2 * M) / 3] * 3)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=(W, H), leftMargin=M, rightMargin=M, topMargin=116, bottomMargin=26, title=f"Truck {truck} Loading Report")
    doc.leftMargin = doc.rightMargin = M
    body = [tb, Spacer(1, 8)] + ([side] if side else [a, Spacer(1, 6), b]) + [P(x, 7.4) for x in notes] + [KeepTogether([Spacer(1, 34), sg])]
    doc._frame_pad = 0
    doc.build(body, onFirstPage=head, onLaterPages=head)
    return buf.getvalue()


def truck_xlsx(truck, rows, amt=True):
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    BLUE, RED = "2828BC", "C81E1E"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); ws = wb.active; ws.title = "Truck Report"
    heads = [("SN", 6), ("Docket No.", 19), ("Date", 12), ("Consignor", 26), ("Consignee", 26), ("From", 14), ("To", 14), ("Pkg", 8), ("Packing", 13), ("Said to Contain", 28),
             ("Weight", 11), ("Weight (KG)", 12), ("Type", 9)] + ([("Amount (Rs)", 14)] if amt else [])
    n = len(heads); lc = chr(64 + n); drv, dph = truck_driver(rows)
    for r_, (txt, sz, col, fill) in enumerate(((cfg("COMPANY_NAME").upper(), 16, RED, None), (re.sub(r"\s*\n\s*", ", ", cfg("COMPANY_ADDRESS")) + f"  |  Mob: {cfg('MOBILES')}  |  GSTIN: {cfg('GSTIN')}", 9, "333333", None),
                                               (f"TRUCK LOADING REPORT  -  {truck}" + (f"   |   Driver: {drv} {dph}" if drv or dph else ""), 12, "FFFFFF", BLUE)), 1):
        ws.merge_cells(f"A{r_}:{lc}{r_}"); c = ws[f"A{r_}"]; c.value = txt; c.font = F(size=sz, bold=r_ != 2, color=col)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); ws.row_dimensions[r_].height = 24
        if fill:
            c.fill = PatternFill("solid", fgColor=fill)
    for i, (h, w) in enumerate(heads, 1):
        c = ws.cell(4, i, h); c.font = F(size=10, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor=BLUE); c.border = box
        c.alignment = Alignment(horizontal="center", vertical="center"); ws.column_dimensions[chr(64 + i)].width = w
    for j, r in enumerate(rows):
        i = 5 + j
        pk, packing, _d = items_summary(r.get("items") or [])
        vals = [j + 1, r["lr_no"], _lr_date(r) or str(r.get("date")), r.get("consignor"), r.get("consignee"), r.get("frm"), r.get("to"), num(pk) or pk, packing, truck_goods(r), wtxt(r), wt_kg(r), r.get("ftype")]
        for k, v in enumerate(vals + ([lr_total(r)] if amt else []), 1):
            c = ws.cell(i, k, v); c.font = F(size=10); c.border = box
            if isinstance(v, str) and v.startswith("="):
                c.data_type = "s"
            c.alignment = Alignment(horizontal="center" if k in (1, 2, 3, 8, 13) else "right" if k in (11, 12, 14) else "left", vertical="center", wrap_text=True)
        ws.cell(i, 3).number_format = "dd-mm-yyyy"; ws.cell(i, 12).number_format = "#,##0.###"
        if amt:
            ws.cell(i, 14).number_format = "#,##0.00"
        _xl_wrap_row(ws, i, [(4, 26), (5, 26), (6, 14), (7, 14), (9, 13), (10, 28)])
    e = 5 + len(rows)
    for k in range(1, n + 1):
        c = ws.cell(e, k); c.font = F(size=10.5, bold=True); c.border = box; c.fill = PatternFill("solid", fgColor="FFF3E0")
    ws.cell(e, 1, "Total"); ws.cell(e, 2, len(rows)); ws.cell(e, 2).number_format = '0" LR"'
    for k in (8, 12) + ((14,) if amt else ()):
        L = chr(64 + k); ws.cell(e, k, f"=SUM({L}5:{L}{e - 1})"); ws.cell(e, k).number_format = "#,##0.00" if k == 14 else "#,##0.###"
    ws.freeze_panes = "A5"; ws.print_title_rows = "4:4"; ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0; ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.sheet_view.showGridLines = False
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def truck_page():
    st.subheader("🚛 Truck Report")
    st.caption("Truck number chunein - us gaadi mein jitni LR ka maal load hua hai, sab ek saath dikhega.")
    try:
        rows = lr_all()
    except Exception as e:
        st.error(f"LR nahi mil paye: {e}"); return
    by = {}
    for r in rows:
        if truck_key(r.get("truck")):
            by.setdefault(truck_key(r["truck"]), []).append(r)
    miss = [r["lr_no"] for r in rows if not truck_key(r.get("truck"))]
    if miss:
        st.warning(f"{len(miss)} LR mein truck number nahi hai, wo kisi truck report mein nahi aayengi: " + ", ".join(miss[:8]) + (" ..." if len(miss) > 8 else ""))
    if not by:
        st.info("Abhi kisi LR mein truck number nahi hai. LR form mein 'Truck No.' bharein."); return
    last = {k: max(str(r.get("date")) for r in v) for k, v in by.items()}
    order = sorted(by, key=lambda k: last[k], reverse=True)
    ss = st.session_state
    if ss.get("tk_pick") not in order:
        ss["tk_pick"] = order[0]
    tk = st.selectbox("Truck number", order, key="tk_pick", format_func=lambda k: f"{k}  |  aakhri loading {dmy(last[k], '-')}  |  kul {len(by[k])} LR")
    mode = st.radio("Kaunsi loading?", ["Loading ki date chunein", "Kab se kab tak"], horizontal=True, key="tk_mode")
    if mode == "Kab se kab tak":
        c1, c2 = st.columns(2)
        a = c1.date_input("Kab se", value=dt.date.today().replace(day=1), format="DD-MM-YYYY", key="tk_from")
        b = c2.date_input("Kab tak", value=dt.date.today(), format="DD-MM-YYYY", key="tk_to")
        if b < a:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return
        sel = truck_rows(tk, d_from=a, d_to=b); ident = f"{tk}~{a}~{b}"
    else:
        cnt = {}
        for r in by[tk]:
            cnt[str(r.get("date"))] = cnt.get(str(r.get("date")), 0) + 1
        ds = sorted(cnt, reverse=True)
        pick = st.multiselect("Loading date (ek se zyada din load hui ho to sab chunein)", ds, default=ds[:1], key=f"tk_d_{tk}", format_func=lambda x: f"{dmy(x, '-')} ({cnt[x]} LR)")
        sel = truck_rows(tk, dates=set(pick)); ident = f"{tk}~" + ",".join(sorted(pick))
        if len(ds) > len(pick):
            st.caption(f"Is truck ki {sum(cnt[x] for x in ds if x not in pick)} LR doosri dates ki bhi hain - upar se date jodein to wo bhi aayengi.")
    amt = st.checkbox("Report mein Amount (Rs) dikhayein", value=True, key="tk_amt", help="Driver ya gaadi maalik ko bhejni ho aur rakam na dikhani ho to tick hata dein.")
    ident += "~1" if amt else "~0"
    if not sel:
        st.info("Is chunaav mein koi LR nahi hai."); return
    t = truck_totals(sel); drv, dph = truck_driver(sel)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("LR", len(sel)); k2.metric("Packages", f"{t['pk']:g}"); k3.metric("Weight", kg_txt(t["wt"])); k4.metric("Amount", f"₹ {inr(t['total'])}" if amt else "-")
    if drv or dph:
        st.write(f"**Driver:** {drv}  {dph}")
    if t["pk_bad"] or t["wt_bad"]:
        st.caption(f"Jod mein nahi jude: {t['pk_bad']} LR bina package number, {t['wt_bad']} LR bina weight.")
    tab = []
    for r in sel:
        pk, packing, _d = items_summary(r.get("items") or [])
        tab.append({"Docket No": r["lr_no"], "Date": dmy(r.get("date"), "-"), "Consignor": r["consignor"], "Consignee": r["consignee"], "From": r["frm"], "To": r["to"], "Pkg": pk,
                    "Packing": packing, "Maal": truck_goods(r), "Weight": wtxt(r), "Type": r["ftype"], **({"Amount": inr(lr_total(r))} if amt else {})})
    st.dataframe(pd.DataFrame(tab), hide_index=True, use_container_width=True)
    c1, c2 = st.columns(2)
    c1.markdown("**Kahan kitna maal**")
    c1.dataframe(pd.DataFrame([{"To": k, "LR": v[0], "Pkg": f"{v[1]:g}", "Weight": kg_txt(v[2])} for k, v in sorted(t["dest"].items())]), hide_index=True, use_container_width=True)
    c2.markdown("**Freight type**")
    c2.dataframe(pd.DataFrame([{"Type": k, "LR": v[0], **({"Amount": inr(v[1])} if amt else {})} for k, v in sorted(t["by"].items())]), hide_index=True, use_container_width=True)
    pdf = make_truck_pdf(tk, sel, amt)
    base = f"Truck {tk} {dmy(sel[-1].get('date'), '-')}"
    b1, b2, b3 = st.columns(3)
    b1.download_button("📄 PDF", pdf, file_name=base + ".pdf", mime="application/pdf", type="primary", use_container_width=True)
    b2.download_button("📥 Excel", truck_xlsx(tk, sel, amt), file_name=base + ".xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
    with b3:
        print_button(pdf, "🖨️ Print", "tkp")
    link = doc_link("T", ident)
    msg = "\n".join(x for x in (f"*{cfg('COMPANY_NAME')}*", f"Truck No: {tk}", f"Loading: {', '.join(sorted({dmy(r.get('date'), '-') for r in sel}))}",
                                f"Kul LR: {len(sel)}  |  Packages: {t['pk']:g}  |  Weight: {kg_txt(t['wt'])}", f"Report PDF: {link}" if link else "") if x)
    wa_panel(pdf, base + ".pdf", msg, [("Driver", dph)], "truck")


def doc_viewer():
    """QR / WhatsApp link se khuli LR, bill ya truck report (password nahi, par sirf sahi sign wala link)."""
    q = st.query_params
    kind, ident = str(q.get("k", "")), str(q.get("n", ""))
    try:
        if not hmac.compare_digest(str(q.get("s", "")).encode(), _doc_sig(kind, ident).encode()):
            raise ValueError
        if kind == "T":
            p = ident.split("~")
            rows = truck_rows(p[0], d_from=dt.date.fromisoformat(p[1]), d_to=dt.date.fromisoformat(p[2])) if len(p) == 4 else truck_rows(p[0], dates=set(p[1].split(",")))
            pdf, name, head = make_truck_pdf(p[0], rows, p[-1] == "1"), f"Truck {p[0]}.pdf", f"🚛 Truck {p[0]} - {len(rows)} LR"
        elif kind == "R":
            p = ident.split("~", 4); a_, b_ = dt.date.fromisoformat(p[0]), dt.date.fromisoformat(p[1])
            rows = trip_rows(a_, b_, p[2], p[4])
            pdf, name, head = make_trip_pdf(rows, a_, b_, p[3], "  |  ".join(x for x in (p[2], f"Driver {p[4]}" if p[4] else "") if x)), "Trip Report.pdf", f"🛣️ Trip Report: {trip_title(a_, b_)}"
        else:
            d = next((x for x in lr_all() if _norm_no(x["lr_no"]) == _norm_no(ident)), None)
            if not d or (kind == "B" and not d.get("bill")):
                raise ValueError
            if kind == "B":
                pdf, name, head = make_bill_pdf(d, d["bill"]), bill_pdf_name(d, d["bill"]), f"🧾 Invoice No: {d['bill'].get('inv_no')}"
            else:
                pdf, name, head = make_pdf(d), pdf_name(d), f"🚚 LR No: {d['lr_no']}"
        st.title(cfg("COMPANY_NAME")); st.subheader(head)
        st.download_button("📄 PDF download karein", pdf, file_name=name, mime="application/pdf", use_container_width=True, type="primary")
        png = pdf_to_png(pdf)
        if png:
            st.image(png, use_container_width=True)
    except Exception:
        st.error("Ye link sahi nahi hai, ya ye LR / bill abhi software mein nahi hai.")
    st.stop()


def time_norm(x):
    """'2:30 pm', '1430', '14.30' -> '14:30'. Samajh na aaye to None, khaali ho to ''."""
    s = str(x or "").strip().lower()
    if not s:
        return ""
    m = re.fullmatch(r"(\d{1,2})\s*[:.\s]?\s*(\d{2})?\s*(am|pm|a\.m\.|p\.m\.)?", s)
    if not m or (m.group(2) is None and not m.group(3)):
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "")[:1]
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "p" else 0)
    return f"{h:02d}:{mi:02d}" if h < 24 and mi < 60 else None


def trips_manual(strict=False):
    try:
        return json.loads(kv_get(TRIP_KEY) or "[]")
    except Exception:
        if strict:
            raise
        return []


def trip_rows(d_from, d_to, truck="", driver="", rows=None):
    """Saari trips: LR se (ek gaadi + ek date + ek time = ek trip) aur haath se jodi hui."""
    by = {}
    for r in (lr_all() if rows is None else rows):
        dd, tk = _lr_date(r), truck_key(r.get("truck"))
        if not tk or not dd or not (d_from <= dd <= d_to):
            continue
        tm = time_norm(r.get("ltime")) or ""
        t = by.setdefault((dd, tk, tm), {"date": dd, "truck": tk, "time": tm, "mats": [], "wt": 0.0, "nowt": 0, "drv": [], "adv": 0.0, "nadv": 0, "lrs": [], "id": ""})
        w = wt_kg(r)
        mat = ", ".join(dict.fromkeys(str(it.get("descr") or it.get("packing") or "").strip().upper() for it in r.get("items") or [] if it.get("descr") or it.get("packing"))) or "-"
        t["mats"].append((mat, (w or 0) / 1000)); t["wt"] += (w or 0) / 1000; t["nowt"] += w is None
        dn = re.sub(r"\s+", " ", str(r.get("driver") or "")).strip().upper()
        if dn and dn not in t["drv"]:
            t["drv"].append(dn)
        t["adv"] += num(r.get("truck_adv")); t["nadv"] += bool(num(r.get("truck_adv"))); t["lrs"].append(r["lr_no"])
    out = list(by.values())
    for m in trips_manual(rows is None):
        try:
            dd = dt.date.fromisoformat(m["date"])
        except (ValueError, KeyError):
            continue
        if d_from <= dd <= d_to:
            w = num(m.get("wt"))
            out.append({"date": dd, "truck": truck_key(m.get("truck")), "time": m.get("time", ""), "mats": [(m.get("material") or "-", w)], "wt": w, "nowt": 0 if w else 1,
                        "drv": [m["driver"]] if m.get("driver") else [], "adv": num(m.get("adv")), "nadv": 0, "lrs": [], "id": m.get("id", "")})
    for t in out:
        t["material"] = ", ".join(dict.fromkeys(x for x, _w in t["mats"])); t["driver"] = ", ".join(t["drv"])
        t["wt"] = round(t["wt"], 3); t["adv"] = round(t["adv"], 2)
    out = [t for t in out if (not truck or t["truck"] == truck) and (not driver or driver in t["drv"])]
    # raat 12 se subah 7 baje wali trip us din ki line mein aakhir mein (aapki sheet jaisa)
    def k(t):
        h = int(t["time"][:2]) if t["time"] else 99
        return (t["date"], h + 24 if h < 7 else h, t["time"], t["truck"])
    return sorted(out, key=k)


def trip_summary(rows):
    """{'VEHICLE': [(naam, trips, MT, advance)], 'MATERIAL': [(naam, trips, MT)], 'DRIVER': [...]} - zyada trip pehle."""
    veh, mat, drv = {}, {}, {}
    for t in rows:
        for g, key in ((veh, t["truck"]), (drv, t["driver"] or "-")):
            v = g.setdefault(key, [0, 0.0, 0.0]); v[0] += 1; v[1] += t["wt"]; v[2] += t["adv"]
        for name in dict.fromkeys(x for x, _w in t["mats"]):
            v = mat.setdefault(name, [0, 0.0]); v[0] += 1; v[1] += sum(w for x, w in t["mats"] if x == name)
    s = lambda g: [(k, v[0], round(v[1], 3)) + ((round(v[2], 2),) if len(v) > 2 else ()) for k, v in sorted(g.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))]
    return {"VEHICLE": s(veh), "MATERIAL": s(mat), "DRIVER": s(drv)}


def trip_title(d_from, d_to):
    last = (d_from.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    if d_from.day == 1 and d_to == last:
        return d_from.strftime("%B %Y")
    return f"{d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')}"


def make_trip_pdf(rows, d_from, d_to, hl="", who=""):
    """Trip Report - aapki sheet jaisa: neela header, hari TOTAL line, neeche vehicle / material / driver ka hisaab. Advance Paid column ke saath."""
    from xml.sax.saxutils import escape
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, KeepTogether
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib import colors
    B, BLU, GRN, LT, GR = "Helvetica-Bold", colors.HexColor("#1158B0"), colors.HexColor("#00E600"), colors.HexColor("#E3EBF8"), colors.HexColor("#808080")
    def P(s, f=B, al=1, sz=9, col=colors.black):
        return Paragraph(escape(str(s)), ParagraphStyle("x", fontName=f, fontSize=sz, leading=sz + 2, alignment=al, textColor=col))
    W, H = 595.0, 842.0; M = 34.0
    def foot(c, doc):
        c.saveState(); c.setFont("Helvetica", 8); c.setFillColor(GR)
        c.drawString(M, 20, f"Printed: {dt.date.today().strftime('%d-%m-%Y')}"); c.drawRightString(W - M, 20, f"Page {doc.page}"); c.restoreState()
    wd = [62, 78, 118, 66, 42, 85, 76]
    data = [[P(h, sz=8.6, col=colors.white) for h in ("DATE", "VEHICLE", "MATERIAL", "NET WT. (MT)", "TIME", "DRIVER", "ADVANCE PAID (Rs)")]]
    sty = [("BACKGROUND", (0, 0), (-1, 0), BLU), ("GRID", (0, 0), (-1, -1), 0.6, GR), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
           ("TOPPADDING", (0, 0), (-1, -1), 2.4), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.6), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]
    for i, t in enumerate(rows, 1):
        on = bool(hl) and t["truck"] == hl
        if on:
            sty.append(("BACKGROUND", (1, i), (1, i), BLU))
        data.append([P(t["date"].strftime("%d-%m-%Y")), P(t["truck"], col=GRN if on else colors.black), P(t["material"]), P(f"{t['wt']:.3f}" if t["wt"] else "-"),
                     P(t["time"] or "-"), P(t["driver"] or "-"), P(inr(t["adv"]) if t["adv"] else "-", al=2)])
    data.append([P("TOTAL"), "", P(f"{len(rows)} TRIPS"), P(f"{sum(t['wt'] for t in rows):.3f}"), "", "", P(inr(sum(t["adv"] for t in rows)), al=2)])
    sty.append(("BACKGROUND", (0, -1), (-1, -1), GRN))
    body = [P(cfg("COMPANY_NAME").upper(), sz=13, col=BLU), Spacer(1, 5), P(trip_title(d_from, d_to) + (f"  -  {who}" if who else ""), sz=11.5), Spacer(1, 7), Table(data, colWidths=wd, repeatRows=1, style=TableStyle(sty))]
    for name, lines in trip_summary(rows).items():
        adv = name != "MATERIAL"
        d2 = [[P(name, al=0), P("TRIPS", al=2), P("NET WT. (MT)", al=2)] + ([P("ADVANCE PAID (Rs)", al=2, sz=8.4)] if adv else [])]
        d2 += [[P(x[0], al=0), P(x[1], "Helvetica", 2), P(f"{x[2]:.3f}", "Helvetica", 2)] + ([P(inr(x[3]) if x[3] else "-", "Helvetica", 2)] if adv else []) for x in lines]
        tb = Table(d2, colWidths=[176, 60, 90] + ([98] if adv else []), hAlign="LEFT", repeatRows=1, style=TableStyle([("BACKGROUND", (0, 0), (-1, 0), LT), ("GRID", (0, 0), (-1, -1), 0.6, GR),
                   ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2)]))
        body += [Spacer(1, 13), KeepTogether([tb]) if len(lines) <= 25 else tb]
    nw = sum(1 for t in rows if t["nowt"])
    if nw:
        body += [Spacer(1, 6), P(f"{nw} trip mein weight adhura hai (LR mein weight nahi ya Fixed) - wo weight jod mein nahi hai.", "Helvetica", 0, 8)]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=(W, H), leftMargin=M - 6, rightMargin=M - 6, topMargin=30, bottomMargin=36, title=f"Trip Report {trip_title(d_from, d_to)}").build(body, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()


def trip_xlsx(rows, d_from, d_to, hl=""):
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    s = Side(style="thin", color="808080"); box = Border(left=s, right=s, top=s, bottom=s)
    fill = lambda c: PatternFill("solid", fgColor=c)
    wb = Workbook(); ws = wb.active; ws.title = "Trip Report"
    def put(r, c, v, bold=True, al="center", col="000000", bg=None, fmt=None, size=10):
        x = ws.cell(r, c, v); x.font = Font(name="Arial", size=size, bold=bold, color=col); x.border = box
        x.alignment = Alignment(horizontal=al, vertical="center", wrap_text=True)
        if isinstance(v, str) and v.startswith("=") and not v.startswith("=SUM("):
            x.data_type = "s"
        if bg:
            x.fill = fill(bg)
        if fmt:
            x.number_format = fmt
    for r_, txt in ((1, cfg("COMPANY_NAME").upper()), (2, trip_title(d_from, d_to))):
        ws.merge_cells(f"A{r_}:G{r_}"); c = ws.cell(r_, 1, txt); c.font = Font(name="Arial", size=14 if r_ == 1 else 12, bold=True); c.alignment = Alignment(horizontal="center")
    for i, (h, w) in enumerate((("DATE", 13), ("VEHICLE", 16), ("MATERIAL", 28), ("NET WT. (MT)", 15), ("TIME", 10), ("DRIVER", 20), ("ADVANCE PAID (Rs)", 20)), 1):
        put(3, i, h, col="FFFFFF", bg="1158B0"); ws.column_dimensions[chr(64 + i)].width = w
    for j, t in enumerate(rows):
        r = 4 + j; on = bool(hl) and t["truck"] == hl
        put(r, 1, t["date"], fmt="dd-mm-yyyy"); put(r, 2, t["truck"], col="00E600" if on else "000000", bg="1158B0" if on else None); put(r, 3, t["material"])
        put(r, 4, t["wt"] or None, fmt="0.000"); put(r, 5, t["time"]); put(r, 6, t["driver"]); put(r, 7, t["adv"] or None, al="right", fmt="#,##0.00")
        _xl_wrap_row(ws, r, [(3, 28), (6, 20)])
    e = 4 + len(rows)
    for i, v in enumerate(("TOTAL", None, f"{len(rows)} TRIPS", f"=SUM(D4:D{e - 1})", None, None, f"=SUM(G4:G{e - 1})"), 1):
        put(e, i, v, bg="00E600", al="right" if i == 7 else "center", fmt="0.000" if i == 4 else "#,##0.00" if i == 7 else None)
    r = e + 2
    for name, lines in trip_summary(rows).items():
        adv = name != "MATERIAL"
        for i, h in zip((3, 4, 5, 6), (name, "NET WT. (MT)", "TRIPS", "ADVANCE PAID (Rs)")):
            if i != 6 or adv:
                put(r, i, h, bg="E3EBF8", al="left" if i == 3 else "right")
        for x in lines:
            r += 1
            put(r, 3, x[0], al="left"); put(r, 4, x[2], bold=False, al="right", fmt="0.000"); put(r, 5, x[1], bold=False, al="right")
            if adv:
                put(r, 6, x[3], bold=False, al="right", fmt="#,##0.00")
        r += 2
    ws.freeze_panes = "A4"; ws.print_title_rows = "3:3"; ws.page_setup.paperSize = ws.PAPERSIZE_A4; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.sheet_view.showGridLines = False
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def _trip_save_cb():
    ss = st.session_state
    g = lambda k: re.sub(r"\s+", " ", str(ss.get("tr_" + k, "") or "")).strip()
    tm = time_norm(g("time"))
    bad = "Vehicle number zaroori hai." if not truck_key(g("truck")) else "Material zaroori hai." if not g("mat") else "Net weight sirf number mein likhein (MT), jaise 32.820" if not re.fullmatch(r"\d+(\.\d+)?", g("wt")) else \
          "Time aise likhein: 14:03 ya 2:03 pm" if tm is None else "Advance mein sirf number likhein." if g("adv") and not re.fullmatch(r"[\d,]*\.?\d+", g("adv")) else ""
    if bad:
        ss["trmsg"] = ("error", bad); return
    if num(g("wt")) > 200:
        ss["trmsg"] = ("error", "Net weight MT mein likhein (KG mein nahi), jaise 32.820"); return
    try:
        rows = trips_manual(True)
        rec = {"date": str(ss["tr_date"]), "truck": truck_key(g("truck")), "material": g("mat").upper(), "wt": g("wt"), "time": tm, "driver": g("drv").upper(), "adv": g("adv")}
        eid = ss.get("tr_edit")
        if not eid and any({k: v for k, v in x.items() if k != "id"} == rec for x in rows):
            ss["trmsg"] = ("error", "Bilkul yahi trip pehle se judi hui hai. Dobara nahi jodi."); return
        import uuid
        rec["id"] = eid or uuid.uuid4().hex[:12]
        rows = [rec if x.get("id") == eid else x for x in rows] if eid and any(x.get("id") == eid for x in rows) else rows + [rec]
        kv_set(TRIP_KEY, json.dumps(rows, ensure_ascii=False))
        ss["trmsg"] = ("success", f"Trip {'badal di' if eid else 'jud'} gayi: {rec['truck']}, {rec['material']}, {num(rec['wt']):.3f} MT")
        ss["tr_edit"] = None
        for k in ("wt", "time", "adv"):   # date, gaadi, material, driver agli trip ke liye bhare rehte hain
            ss["tr_" + k] = ""
    except Exception as e:
        ss["trmsg"] = ("error", f"Save nahi hua: {e}")


def _trip_edit_cb(m):
    ss = st.session_state
    ss["tr_edit"] = m["id"]; ss["tr_date"] = dt.date.fromisoformat(m["date"])
    for k, f in (("truck", "truck"), ("mat", "material"), ("wt", "wt"), ("time", "time"), ("drv", "driver"), ("adv", "adv")):
        ss["tr_" + k] = str(m.get(f, "") or "")


def _trip_cancel_cb():
    ss = st.session_state
    ss["tr_edit"] = None
    for k in ("wt", "time", "adv"):
        ss["tr_" + k] = ""


def _trip_del_cb(i):
    try:
        kv_set(TRIP_KEY, json.dumps([x for x in trips_manual(True) if x.get("id") != i], ensure_ascii=False))
        st.session_state["tr_edit"] = None; st.session_state["trmsg"] = ("success", "Trip hata di.")
    except Exception as e:
        st.session_state["trmsg"] = ("error", f"Nahi hati: {e}")


def _trip_pick_cb(src, dst):
    ss = st.session_state
    if ss.get(src):
        ss[dst] = ss[src]
    ss[src] = None


def trip_page():
    ss = st.session_state; today = dt.date.today()
    st.subheader("🛣️ Trip Report")
    st.caption("LR mein truck number ho to trip apne aap aati hai. Bina LR wali trip neeche form se jodein.")
    allm = trips_manual()
    ss.setdefault("tr_date", today)
    if "trmsg" in ss:
        k_, t_ = ss.pop("trmsg"); getattr(st, k_)(t_)
    ed = ss.get("tr_edit")
    with st.expander("✏️ Trip badlein" if ed else "➕ Nayi trip jodein (bina LR wali)", expanded=bool(ed) or bool(ss.get("tr_truck"))):
        opts = {"tr_truck": sorted(set(truck_names()) | {m["truck"] for m in allm}), "tr_mat": sorted({m["material"] for m in allm if m.get("material")}), "tr_drv": sorted({m["driver"] for m in allm if m.get("driver")})}
        for col_, (k, lab) in zip(st.columns(3), (("tr_truck", "vehicle"), ("tr_mat", "material"), ("tr_drv", "driver"))):
            col_.selectbox(f"📋 Saved {lab}", opts[k], index=None, key="pk_" + k, placeholder="Chunein", on_change=_trip_pick_cb, args=("pk_" + k, k))
        a, b, c = st.columns(3)
        a.date_input("Date", key="tr_date", format="DD-MM-YYYY"); b.text_input("Vehicle", key="tr_truck", placeholder="MH43AB1234"); c.text_input("Material", key="tr_mat")
        a.text_input("Net Wt. (MT)", key="tr_wt", placeholder="32.820"); b.text_input("Time", key="tr_time", placeholder="14:03"); c.text_input("Driver", key="tr_drv")
        a.text_input("Advance Paid Rs.", key="tr_adv", placeholder="na ho to khaali")
        st.button("💾 Badlav save karein" if ed else "➕ Trip jodein", type="primary", use_container_width=True, on_click=_trip_save_cb)
        if ed:
            st.button("Badalna rehne dein", use_container_width=True, on_click=_trip_cancel_cb)
    mode = st.radio("Kis samay ki report?", ["Mahina", "Apni dates"], horizontal=True, key="tp_mode")
    if mode == "Mahina":
        ms, y, m = [], today.year, today.month
        for _ in range(24):
            ms.append(dt.date(y, m, 1)); y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        d_from = st.selectbox("Mahina", ms, format_func=lambda x: x.strftime("%B %Y"), key="tp_month")
        d_to = (d_from.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    else:
        a, b = st.columns(2)
        d_from = a.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key="tp_from"); d_to = b.date_input("Kab tak", value=today, format="DD-MM-YYYY", key="tp_to")
        if d_to < d_from:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return
    try:
        lrs = lr_all(); trips_manual(True); full = trip_rows(d_from, d_to, rows=lrs)
    except Exception as e:
        st.error(f"Trip nahi mil payi: {e}"); return
    a, b, c = st.columns(3)
    trucks = sorted({t["truck"] for t in full}); drivers = sorted({x for t in full for x in t["drv"]})
    for k, o in (("tp_truck", trucks), ("tp_drv", drivers)):
        if ss.get(k) and ss[k] not in o:
            ss[k] = ""
    tk = a.selectbox("Vehicle", [""] + trucks, key="tp_truck", format_func=lambda x: x or "Saari gaadiyan")
    dv = b.selectbox("Driver", [""] + drivers, key="tp_drv", format_func=lambda x: x or "Saare driver")
    rows = [t for t in full if (not tk or t["truck"] == tk) and (not dv or dv in t["drv"])]
    vs = [x[0] for x in trip_summary(rows)["VEHICLE"]]
    if ss.get("tp_hl") and ss["tp_hl"] not in vs:
        ss["tp_hl"] = ""
    hl = c.selectbox("Kis gaadi ko neele rang mein dikhayein?", [""] + vs, key="tp_hl", format_func=lambda x: x or "Kisi ko nahi")
    if not rows:
        st.info("Is samay mein koi trip nahi hai."); return
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Trips", len(rows)); k2.metric("Net Wt. (MT)", f"{sum(t['wt'] for t in rows):.3f}"); k3.metric("Advance Paid", f"₹ {inr(sum(t['adv'] for t in rows))}"); k4.metric("Gaadiyan", len(vs))
    dbl = [t for t in rows if t["nadv"] > 1]
    if dbl:
        st.warning("⚠️ In trips ki ek se zyada LR mein advance likha hai, sab jod diya gaya hai. Ek hi advance do baar to nahi likha? " + "; ".join(f"{t['truck']} {t['date'].strftime('%d-%m')} ({', '.join(t['lrs'])})" for t in dbl[:5]))
    nw = sum(1 for t in rows if t["nowt"])
    if nw:
        st.caption(f"{nw} trip mein weight adhura hai (LR mein weight nahi ya Fixed) - wo jod mein nahi hai.")
    st.dataframe(pd.DataFrame([{"DATE": t["date"].strftime("%d-%m-%Y"), "VEHICLE": t["truck"], "MATERIAL": t["material"], "NET WT. (MT)": f"{t['wt']:.3f}" if t["wt"] else "-", "TIME": t["time"] or "-",
                                "DRIVER": t["driver"] or "-", "ADVANCE PAID": inr(t["adv"]) if t["adv"] else "-", "LR": ", ".join(t["lrs"]) or "Form se"} for t in rows]), hide_index=True, use_container_width=True)
    for tab, (name, lines) in zip(st.tabs(["🚛 Vehicle-wise", "📦 Material-wise", "👤 Driver-wise"]), trip_summary(rows).items()):
        tab.dataframe(pd.DataFrame([{name: x[0], "TRIPS": x[1], "NET WT. (MT)": f"{x[2]:.3f}", **({"ADVANCE PAID": inr(x[3])} if len(x) > 3 else {})} for x in lines]), hide_index=True, use_container_width=True)
    who = "  |  ".join(x for x in (tk, f"Driver {dv}" if dv else "") if x)
    pdf = make_trip_pdf(rows, d_from, d_to, hl, who)
    base = re.sub(r"[^A-Za-z0-9 _.-]+", "", f"Trip Report {trip_title(d_from, d_to)} {tk} {dv}").strip()
    b1, b2, b3 = st.columns(3)
    b1.download_button("📄 PDF", pdf, file_name=base + ".pdf", mime="application/pdf", type="primary", use_container_width=True, key="tp_pdf")
    b2.download_button("📥 Excel", trip_xlsx(rows, d_from, d_to, hl), file_name=base + ".xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True, key="tp_xl")
    with b3:
        print_button(pdf, "🖨️ Print", "tpp")
    link = doc_link("R", "~".join((str(d_from), str(d_to), tk, hl, dv)))
    wa_panel(pdf, base + ".pdf", "\n".join(x for x in (f"*{cfg('COMPANY_NAME')}*", f"Trip Report: {trip_title(d_from, d_to)}", who, f"Trips: {len(rows)}  |  Net Wt: {sum(t['wt'] for t in rows):.3f} MT",
             f"Advance Paid: Rs {inr(sum(t['adv'] for t in rows))}", f"Report PDF: {link}" if link else "") if x), [], "trip")
    ids = {t["id"] for t in rows if t["id"]}
    mine = [m for m in allm if m.get("id") in ids]
    if mine:
        with st.expander("✏️ Form se jodi trip badlein / hatayein"):
            m = st.selectbox("Kaunsi trip?", sorted(mine, key=lambda x: (x["date"], x["time"]), reverse=True), key="tp_pick",
                             format_func=lambda x: f"{dmy(x['date'], '-')} | {x['truck']} | {x['material']} | {x['wt']} MT | {x['time'] or '-'} | {x['driver'] or '-'}")
            a, b = st.columns(2)
            a.button("✏️ Badlein", use_container_width=True, on_click=_trip_edit_cb, args=(m,), key="tp_ed"); b.button("🗑️ Hatayein", use_container_width=True, on_click=_trip_del_cb, args=(m["id"],), key="tp_del")
    st.caption("LR wali trip mein kuch badalna ho to Saved LR se wo LR edit karein.")


# ---------- Password (login ID nahi, sirf password) ----------
import secrets as _secrets

def _pw_hash(pw, salt=None):
    salt = salt or _secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${h}"

def _pw_ok(pw, stored):
    try:
        salt, h = stored.split("$", 1)
        return hmac.compare_digest(_pw_hash(pw, salt).split("$", 1)[1], h)
    except Exception:
        return False

def pw_get():
    """Saved password ka hash ('' = abhi password nahi bana). Online ho to Supabase, warna lr.db."""
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/{TABLE}?select=data&lr_no=eq.{PW_ROW}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k='APP_PASSWORD_HASH'").fetchone()
    return r[0] if r and r[0] else ""

def pw_set(pw):
    hv = _pw_hash(pw)
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/" + TABLE + "?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": PW_ROW, "data": hv, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values('APP_PASSWORD_HASH', ?)", (hv,))

def pw_check(pw, stored):
    """Saved password, ya secrets ka MASTER_PASSWORD (password bhool jaane par)."""
    master = str(S.get("MASTER_PASSWORD", "")).strip()
    return bool(pw) and ((stored and _pw_ok(pw, stored)) or (master and hmac.compare_digest(pw, master)))

def login_gate():
    ss = st.session_state
    if ss.get("auth"):
        return
    try:
        stored = pw_get()
    except Exception as e:
        st.error(f"Password check nahi ho paya: {e}")
        st.stop()
    if os.path.exists(LOGO):
        st.image(LOGO, width=170)
    st.title(cfg("COMPANY_NAME"))
    if not stored:
        st.subheader("🔐 Naya password banayein")
        st.caption("Pehli baar: app ke liye password rakhein. Aage se app kholne par sirf yahi password daalna hoga.")
        with st.form("pw_new"):
            p1 = st.text_input("Naya password", type="password")
            p2 = st.text_input("Password dobara", type="password")
            if st.form_submit_button("✅ Password set karein", type="primary", use_container_width=True):
                if len(p1) < 4:
                    st.error("Password kam se kam 4 akshar ka rakhein.")
                elif p1 != p2:
                    st.error("Dono password ek jaise nahi hain.")
                else:
                    try:
                        pw_set(p1); ss["auth"] = True; st.rerun()
                    except Exception as e:
                        st.error(f"Password save nahi hua: {e}")
    else:
        st.subheader("🔐 Password daalein")
        with st.form("pw_login"):
            p = st.text_input("Password", type="password")
            if st.form_submit_button("🔓 Kholein", type="primary", use_container_width=True):
                if pw_check(p, stored):
                    ss["auth"] = True; st.rerun()
                else:
                    st.error("Password galat hai.")
    st.stop()

if "k" in st.query_params:
    doc_viewer()

# ---------- SOFTWARE_ACCESS (Secrets): "on" / "off" - poora software chalu ya band ----------
def access_on():
    """Secrets mein SOFTWARE_ACCESS na ho to chalu. off / false / no / 0 / band = band."""
    v = next((v for k, v in S.items() if str(k).strip().upper() == "SOFTWARE_ACCESS"), "on")
    return str(v).strip().lower() not in ("off", "false", "no", "0", "band", "stop", "disabled")

if not access_on():
    st.session_state["auth"] = False      # jo pehle se login hain wo bhi bahar
    st.title("🚚 " + (cfg("COMPANY_NAME") or "Voice LR"))
    st.error("🔒 Software ka access abhi band hai.")
    st.info(str(S.get("ACCESS_MESSAGE") or "Dobara chalu karwane ke liye SSG Softech Solution se sampark karein: 9993199719"))
    st.caption("Aapka saara data surakshit hai.")
    st.stop()

login_gate()

# ---------- UI ----------
init()   # yahan, taaki saare helper functions pehle ban chuke hon (warna agla LR number galat aata tha)
_h1, _h2 = st.columns([1, 4], vertical_alignment="center")
if os.path.exists(LOGO):
    _h1.image(LOGO, width=130)
_h2.title(cfg("COMPANY_NAME"))
_h2.caption("Bolkar LR, Bill aur Truck Report")
st.title("🎤 बोलकर या फॉर्म भरकर LR बनाएं")
with st.expander("📲 Mobile par icon banayein – baar baar WhatsApp mein link na dhoondhein"):
    st.markdown(
        "Ek baar ye kar lein, phir mobile ki screen par software ka **icon** ban jayega. Us par tap karte hi software seedha khulega.\n\n"
        "**Android (Chrome):**\n"
        "1. Ye software **Chrome** mein kholein (WhatsApp ke andar khula ho to upar ⋮ dabakar **Open in Chrome** chunein).\n"
        "2. Chrome mein upar daayein **⋮ (teen dot)** dabayein.\n"
        "3. **Add to Home screen** (ya *Home screen par jodein*) dabayein, naam rakhein, phir **Add**.\n\n"
        "**iPhone (Safari):**\n"
        "1. Ye software **Safari** mein kholein.\n"
        "2. Neeche **Share ⬆️** button dabayein.\n"
        "3. **Add to Home Screen** chunkar **Add** dabayein.\n\n"
        "💡 Computer par: Chrome mein upar address bar ke paas ⭐ dabakar bookmark kar lein, ya ⋮ → *Cast, save and share* → **Install page as app**."
    )
st.markdown("<style>[data-testid=stMetricValue]{font-size:1.45rem}</style>", unsafe_allow_html=True)   # badi rakam poori dikhe
# ---------- 💾 Backup / Restore (saara data ek file mein; password kabhi file mein nahi jaata) ----------
def _bk_skip(k):
    k = str(k or "")
    return k == globals().get("PW_ROW", "__APP_PASSWORD__") or "PASSWORD" in k.upper()

def _bk_sb_fetch(sb):
    import requests
    out, off = [], 0
    while True:
        r = requests.get(sb[0] + "/rest/v1/" + TABLE + f"?select=lr_no,data,updated&order=lr_no.asc&limit=1000&offset={off}", headers=sb[1], timeout=60)
        _chk(r)
        part = r.json()
        out += part; off += len(part)
        if len(part) < 1000:
            return out

def backup_make():
    """Saare LR, bill, party aur settings ek JSON dict mein."""
    out = {"app": "VoiceLR", "made": dt.datetime.now().isoformat(timespec="seconds"), "version": 1,
           "rows": [], "settings": {}, "parties": []}
    sb = _sb()
    if sb:
        for x in _bk_sb_fetch(sb):
            if not _bk_skip(x.get("lr_no")):
                out["rows"].append({"lr_no": x["lr_no"], "data": x.get("data") or "", "updated": x.get("updated") or ""})
    else:
        for d in lr_all(True):
            out["rows"].append({"lr_no": d["lr_no"], "data": json.dumps(lr_pack(d), ensure_ascii=False), "updated": d.get("_updated", "")})
    with db() as c:   # Company Details aur baaki settings
        try:
            for k, v in c.execute("select k, v from settings"):
                if not _bk_skip(k):
                    out["settings"][k] = v
        except Exception:
            pass
        try:
            out["parties"] = [r[0] for r in c.execute("select name from parties")]
        except Exception:
            pass
    return out

def backup_excel(bk):
    """Padhne layak Excel: LR sheet + Bills sheet (sirf dekhne/rakhne ke liye; restore JSON se hota hai)."""
    import io
    lrs, bills = [], []
    for x in bk["rows"]:
        if str(x["lr_no"]).startswith("__"):
            continue
        try:
            d = json.loads(x["data"])
        except Exception:
            continue
        try:
            pk, pg, ds = items_summary(d.get("items") or [])
        except Exception:
            pk, pg, ds = d.get("packages", ""), d.get("packing", ""), d.get("descr", "")
        lrs.append({"LR No": d.get("lr_no", ""), "Date": d.get("date", ""), "Consignor": d.get("consignor", ""),
                    "Consignee": d.get("consignee", ""), "From": d.get("frm", ""), "To": d.get("to", ""),
                    "Truck": d.get("truck", ""), "Packages": pk, "Packing": pg, "Description": ds,
                    "Weight": d.get("weight", ""), "Freight": d.get("freight", ""), "Advance": d.get("advance", ""),
                    "Pay Type": d.get("ftype", ""), "PO No": d.get("po_no", ""), "Bill No": (d.get("bill") or {}).get("inv_no", "")})
        b = d.get("bill")
        if b:
            bills.append({"Bill No": b.get("inv_no", ""), "Bill Date": b.get("inv_date", ""), "Party": b.get("buyer", ""),
                          "LR No": d.get("lr_no", ""), "Amount": b.get("amount", "") or d.get("freight", ""),
                          "Tax": b.get("tax", ""), "Remarks": b.get("remarks", "")})
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame(lrs or [{"LR No": ""}]).to_excel(w, sheet_name="LR", index=False)
        pd.DataFrame(bills or [{"Bill No": ""}]).to_excel(w, sheet_name="Bills", index=False)
    return buf.getvalue(), len(lrs), len(bills)

def backup_restore(bk):
    """Backup file ka data wapas daalta hai. Jo LR software mein abhi hain aur file mein nahi, wo nahi mitte."""
    rows = [x for x in bk.get("rows", []) if x.get("lr_no") and not _bk_skip(x.get("lr_no"))]
    n = 0
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        for i in range(0, len(rows), 500):
            part = [{"lr_no": x["lr_no"], "data": x["data"], "updated": x.get("updated") or "2000-01-01T00:00:00Z"} for x in rows[i:i + 500]]
            r = requests.post(sb[0] + "/rest/v1/" + TABLE + "?on_conflict=lr_no", headers=h, timeout=60, json=part)
            _chk(r)
        n = len([x for x in rows if not str(x["lr_no"]).startswith("__")])
    else:
        for x in rows:
            if str(x["lr_no"]).startswith("__"):
                kv_set(x["lr_no"], x["data"])
                continue
            try:
                d = json.loads(x["data"])
            except Exception:
                continue
            d.setdefault("lr_no", x["lr_no"])
            try:
                d["packages"], d["packing"], d["descr"] = items_summary(d.get("items") or [])
            except Exception:
                pass
            for k in ("consignor", "consignee"):
                d.setdefault(k, "")
            lr_save(d); n += 1
    with db() as c:
        for k, v in (bk.get("settings") or {}).items():
            if not _bk_skip(k):
                c.execute("insert or replace into settings values(?,?)", (k, v))
        for p in bk.get("parties") or []:
            try:
                c.execute("insert or ignore into parties values(?)", (p,))
            except Exception:
                pass
    try:
        _lr_cache().clear()
    except Exception:
        pass
    st.cache_data.clear()
    return n

def backup_page():
    st.subheader("💾 Data Backup / Restore")
    if "is_super" in globals() and not is_super():
        st.warning("Backup / Restore sirf Super Admin kar sakta hai.")
        return
    try:
        where = storage_mode()
    except Exception:
        where = "Supabase (online)" if _sb() else "Is computer ki file"
    st.caption(f"Data abhi yahan hai: **{where}**. Hafte mein kam se kam ek baar backup download karke mobile / computer / Google Drive mein rakh lein.")
    st.markdown("#### 1️⃣ Backup download karein")
    if st.button("📦 Backup taiyaar karein", type="primary", key="bk_make"):
        try:
            with st.spinner("Saara data ikattha ho raha hai..."):
                bk = backup_make()
                st.session_state["_bk"] = (json.dumps(bk, ensure_ascii=False).encode("utf-8"), backup_excel(bk), bk["made"])
        except Exception as e:
            st.error(f"Backup nahi ban paya: {e}")
    if st.session_state.get("_bk"):
        js, (xl, n_lr, n_bill), made = st.session_state["_bk"]
        stamp = made[:16].replace(":", "-").replace("T", "_")
        st.success(f"Backup taiyaar ({made[:16].replace('T', ' ')}): **{n_lr} LR**, **{n_bill} Bill**.")
        a, b_ = st.columns(2)
        a.download_button("⬇️ Poora Backup (.json) – restore ke liye", js, f"VoiceLR_Backup_{stamp}.json", "application/json",
                          use_container_width=True, key="bk_dl_json")
        b_.download_button("⬇️ Excel (LR + Bills) – dekhne ke liye", xl, f"VoiceLR_Data_{stamp}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True, key="bk_dl_xl")
        st.caption("🔒 Password backup file mein nahi jaata. JSON file sambhal kar rakhein, isme aapka poora data hai.")
    st.divider()
    st.markdown("#### 2️⃣ Backup se data wapas laayein (Restore)")
    st.caption("Pehle liya hua **.json** backup chunein. File ke LR / Bill software mein wapas aa jayenge. Jo LR abhi software mein hain aur file mein nahi, wo nahi mitenge. Same LR number ho to file wala data lag jayega.")
    up = st.file_uploader("Backup file (.json)", type=["json"], key="bk_up")
    if up is not None:
        try:
            bk = json.loads(up.getvalue().decode("utf-8"))
            assert isinstance(bk, dict) and isinstance(bk.get("rows"), list)
        except Exception:
            st.error("Ye sahi backup file nahi hai. Isi software ka '📦 Backup' wala .json file chunein.")
            return
        n = len([x for x in bk["rows"] if not str(x.get("lr_no", "")).startswith("__")])
        nb = 0
        for x in bk["rows"]:
            try:
                nb += 1 if json.loads(x.get("data") or "{}").get("bill") else 0
            except Exception:
                pass
        st.info(f"File: {str(bk.get('made', ''))[:16].replace('T', ' ')} ka backup – **{n} LR**, **{nb} Bill**.")
        ok = st.checkbox("Haan, main is backup ka data software mein wapas daalna chahta hoon", key="bk_ok")
        if st.button("♻️ Restore karein", type="primary", disabled=not ok, key="bk_restore"):
            try:
                with st.spinner("Data wapas daala ja raha hai..."):
                    cnt = backup_restore(bk)
                st.success(f"✅ {cnt} LR wapas aa gaye. 'Saved LR' / 'Saved Bills' mein dekh lein.")
            except Exception as e:
                st.error(f"Restore nahi ho paya: {e}")

MENU = ["Naya LR", "Saved LR", "🚛 Truck Report", "🛣️ Trip Report", "🧾 Bill", "🗂️ Saved Bills", "🏢 Parties", "📒 LR Register", "📊 Reports", "Company Details", "💾 Backup", "🔐 Password"]
if st.session_state.get("_open_bill_next"):
    open_bill_cb(st.session_state.pop("_open_bill_next"))
page = st.radio("Menu", MENU, horizontal=True, key="page", label_visibility="collapsed")

if page == "💾 Backup":
    backup_page()

if page == "🔐 Password":
    st.subheader("Password badlein")
    with st.form("pw_change", clear_on_submit=True):
        old = st.text_input("Purana password", type="password")
        n1 = st.text_input("Naya password", type="password")
        n2 = st.text_input("Naya password dobara", type="password")
        if st.form_submit_button("💾 Password badlein", type="primary", use_container_width=True):
            try:
                if not pw_check(old, pw_get()):
                    st.error("Purana password galat hai.")
                elif len(n1) < 4:
                    st.error("Naya password kam se kam 4 akshar ka rakhein.")
                elif n1 != n2:
                    st.error("Naye dono password ek jaise nahi hain.")
                else:
                    pw_set(n1)
                    st.success("Password badal gaya. Agli baar naya password daalein.")
            except Exception as e:
                st.error(f"Password nahi badla: {e}")
    st.caption("Password bhool jaayein to Streamlit Secrets mein MASTER_PASSWORD = \"koi password\" daalkar usse khol sakte hain, phir yahan naya password rakh dein.")
    st.divider()
    if st.button("🚪 Logout", use_container_width=True):
        st.session_state["auth"] = False
        st.rerun()

if page == "🧾 Bill":
    bill_page()

if page == "🗂️ Saved Bills":
    saved_bills_page()

if page == "🏢 Parties":
    parties_page()

if page == "📒 LR Register":
    register_page()

if page == "🚛 Truck Report":
    truck_page()

if page == "🛣️ Trip Report":
    trip_page()

if page == "📊 Reports":
    reports_page()


if page == "Naya LR":
    if st.session_state.get("edit_lr"):
        st.info(f"✏️ Edit mode: LR {st.session_state['edit_lr']} - badlav karke PDF download karein, LR apne aap update ho jaayega.")
    _g = st.session_state.get("audio_gen", 0)
    st.audio_input("🎤 Mic dabake bolein, phir rok dein", key=f"mic_{_g}")
    st.file_uploader("📁 Ya voice file upload karein (WhatsApp voice note, mp3, m4a, wav, ogg, opus)",
                     type=["wav", "mp3", "m4a", "aac", "ogg", "opus", "oga", "flac"], key=f"upl_{_g}")
    st.text_area("Ya yahan type karein / bola hua text edit karein", key="spoken", height=80)
    st.button("🤖 Form bharein", type="primary", use_container_width=True, on_click=do_fill)
    if "msg" in st.session_state:
        kind, txt = st.session_state.pop("msg")
        getattr(st, kind)(txt)

    st.subheader("LR Form")
    c1, c2 = st.columns(2)
    c1.text_input("LR / Docket No.", key="f_lr_no")
    c2.date_input("Booking Date", key="f_date", format="DD-MM-YYYY")
    _no = _norm_no(st.session_state["f_lr_no"])
    if _no and _no in lr_numbers() and _norm_no(st.session_state.get("edit_lr")) != _no:
        st.warning(f"⚠️ LR {st.session_state['f_lr_no'].strip()} pehle se ban chuki hai! Naya LR number daalein, "
                   "ya purani LR badalni ho to 'Saved LR' se Edit karein.")
    st.session_state["_pb_full"] = True
    _party_block()
    st.session_state["_pb_full"] = False
    c1, c2 = st.columns(2)
    c1.selectbox("📋 Saved truck chunein", truck_names(), index=None, key="pick_truck", placeholder="Truck number type karke dhoondhein",
                 on_change=_place_pick_cb, args=("truck",))
    c2.selectbox("Mode of Dispatch", MODES, key="f_mode")
    c1, c2, c3 = st.columns(3)
    c1.text_input("Truck No.", key="f_truck", placeholder="MH43AB1234", help="Isi number se Truck Report banti hai.")
    c2.text_input("Driver ka naam", key="f_driver"); c3.text_input("Driver mobile", key="f_driver_ph")
    c1, c2 = st.columns(2)
    c1.text_input("Loading time (Trip Report ke liye)", key="f_ltime", placeholder="14:03", help="Ek hi gaadi, ek hi date aur ek hi time wali saari LR ek trip gini jaati hain. Gaadi din mein do trip kare to har trip ka alag time likhein. Khaali chhodein to us din ki saari LR ek trip.")
    c2.text_input("Driver / gaadi ko Advance Paid Rs.", key="f_truck_adv", placeholder="na ho to khaali", help="Trip Report mein aata hai, LR par nahi chhapta. Ek trip ki kai LR hon to advance sirf ek LR mein likhein.")
    st.markdown("**Items** (No. of Pkg · Packing Type · Said to Contain)")
    for i in range(int(st.session_state["n_items"])):
        if i:
            st.markdown(f"<div style='margin-top:4px;font-size:0.85em;opacity:.7'>Item {i + 1}</div>", unsafe_allow_html=True)
        a, b = st.columns([1, 1.6])
        a.text_input("No. of Pkg.", key=f"f_ipk_{i}", placeholder="Pkgs")
        b.text_input("Packing Type", key=f"f_ipack_{i}", placeholder="Box / Bori / Drum")
        st.text_area("Said to Contain", key=f"f_idesc_{i}", height=72, placeholder="Maal ka naam (lamba ho to bhi yahan poora likhein)")
    i1, i2 = st.columns(2)
    i1.button("➕ Item jodein", use_container_width=True, on_click=add_item, disabled=st.session_state["n_items"] >= MAXI)
    i2.button("➖ Aakhri item hatayein", use_container_width=True, on_click=del_item, disabled=st.session_state["n_items"] <= 1)
    w1, w2, w3 = st.columns(3)
    _wh = "Unit saath mein likhein: 2 MT, 500 KG ya Fixed. Sirf number likha to KG maana jaayega."
    w1.text_input("Actual Weight", key="f_weight", placeholder="2 MT / 500 KG / Fixed", on_change=_lr_rate_cb, help=_wh)
    w2.text_input("Charged Weight", key="f_cweight", placeholder="na ho to khaali", on_change=_lr_rate_cb, help=_wh + " Freight isi par banta hai; khaali ho to Actual par.")
    w3.text_input("L x B x H", key="f_lbh", placeholder="40x30x20 inch")
    st.markdown("**Charges**")
    r1, r2, r3 = st.columns(3)
    r1.text_input("Rate Rs.", key="f_rate", on_change=_lr_rate_cb, placeholder="jaise 8",
                  help="Rate daalte hi Freight Charge apne aap ban jaata hai (Weight x Rate). Freight haath se bhi badal sakte hain. Ye rate bill mein bhi jaata hai.")
    r2.selectbox("Rate kis par", list(RATE_UNITS), key="f_runit", format_func=RATE_UNITS.get, on_change=_lr_rate_cb)
    r3.selectbox("Basic Freight", ["Paid", "To Pay", "TBB"], key="f_ftype")
    _cc = st.columns(3)
    for i, (k, lab) in enumerate(CHARGES):
        _cc[i % 3].text_input(lab + " Rs.", key="f_" + k)
    c1, c2 = st.columns(2)
    c1.selectbox("GST", list(LR_GST), key="f_gst", format_func=LR_GST.get)
    c2.text_input("Party se mila Advance Rs. (LR par nahi chhapta)", key="f_advance")
    c1, c2 = st.columns(2)
    c1.text_input("Invoice Number (ek se zyada ho to comma se alag karein)", key="f_invoice")
    c2.text_input("Value Rs.", key="f_value")
    c1.text_input("E-Way Bill No.", key="f_eway"); c2.text_input("PO Number", key="f_po", placeholder="na ho to khaali")
    st.text_input("Remarks", key="f_remarks")
    st.checkbox("✍️ Stamp + digital signature lagayein", value=True, key="f_sign")
    d = {k: str(st.session_state["f_" + k] or "").strip() for k in KEYS}
    d["truck"] = truck_key(d["truck"])
    if time_norm(d["ltime"]) is None:
        st.warning("⚠️ Loading time aise likhein: 14:03 ya 2:03 pm")
    d["ltime"] = time_norm(d["ltime"]) or ""
    d["items"] = get_items(st.session_state)
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["sign"] = st.session_state["f_sign"]
    d["weight"], d["wunit"] = parse_wt(d["weight"])
    d["cweight"], d["cunit"] = parse_wt(d["cweight"])
    d["ftype"] = st.session_state["f_ftype"]; d["date"] = str(st.session_state["f_date"]); d["gst"] = st.session_state["f_gst"]
    d["consignor_gst"] = str(st.session_state["f_cnor_gst"]).strip().upper()
    d["consignee_gst"] = str(st.session_state["f_cnee_gst"]).strip().upper()
    d["po_no"] = str(st.session_state.get("f_po", "")).strip()
    d["rate"] = str(st.session_state.get("f_rate", "")).strip(); d["runit"] = st.session_state.get("f_runit", "KG")
    _bad = [lab for k, lab in CHARGES + [("advance", "Party se Advance"), ("truck_adv", "Advance Paid"), ("rate", "Rate")] if d[k] and not re.fullmatch(r"[\d,]*\.?\d+", d[k])]
    if _bad:
        st.warning("⚠️ Sirf number likhein: " + ", ".join(_bad) + ". Abhi ye jod mein nahi jud raha.")
    _hr, _sg, _cg = lr_tax(d)
    st.write(f"**Sub Total: Rs {inr(lr_sub(d))}**" + (f"  |  SGST Rs {inr(_sg)} + CGST Rs {inr(_cg)}" if _hr else "") + f"  |  **Grand Total: Rs {inr(lr_total(d))}**"
             + (f"  |  Balance: Rs {inr(lr_total(d) - num(d['advance']))}" if num(d["advance"]) else ""))
    copy_choice("ncopy_new")
    b1, b2, b3 = st.columns(3)
    editing = st.session_state.get("edit_lr")
    sv = "💾 Update" if editing else "💾 Save"
    pdf = make_pdf(d)
    fname = pdf_name(d)
    b1.button(f"{sv} + 📄 PDF", use_container_width=True, type="primary", key='dfr3636', on_click=_defer_cb, args=('dfr3636',))
    _run_defer('dfr3636', dl_cb, (d,), dl=(pdf, fname))
    b2.button(f"{sv} + 📲 WhatsApp", use_container_width=True, key='dfr3638', on_click=_defer_cb, args=('dfr3638',))
    _run_defer('dfr3638', save_wa_cb, (d,))
    b3.button(f"{sv} + 🖨️ Print", use_container_width=True, key='dfr3639', on_click=_defer_cb, args=('dfr3639',))
    _run_defer('dfr3639', save_print_cb, (d,))
    if st.session_state.pop("do_print_lr", False):
        st.caption("LR save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ LR Print karein", "plr", auto=True)
    if "msg2" in st.session_state:
        kind, txt = st.session_state.pop("msg2")
        getattr(st, kind)(txt)
    if st.session_state.get("wa_lr_snap") == json.dumps(lr_pack(d), sort_keys=True, default=str):
        wa_panel(pdf, fname, wa_lr_msg(d), lr_numbers_wa(d), "lr")
    b4, b5 = st.columns(2)
    b4.button("🧾 Is LR ka Bill banayein", use_container_width=True, key='dfr3649', on_click=_defer_cb, args=('dfr3649',))
    _run_defer('dfr3649', bill_from_form_cb, (d,))
    try:
        b5.download_button("🔳 LR ka QR (PNG)", qr_png(lr_qr_payload(d)), file_name=re.sub(r"[^A-Za-z0-9._-]+", "-", d["lr_no"]) + "_QR.png", mime="image/png", use_container_width=True)
    except Exception as e:
        b5.caption(f"QR nahi bana: {e}")
    st.button("➕ Naya LR (form saaf)", use_container_width=True, on_click=reset_form)


def _lr_table(df):
    """Saved LR list: line par click karke LR chunein. Chuni hui rows lautata hai."""
    st.caption("👇 List mein kisi bhi LR ki line par click karein, neeche uske Edit / Bill / Print button aa jayenge.")
    try:
        ev = st.dataframe(df, use_container_width=True, hide_index=True, on_select="rerun",
                          selection_mode="single-row", key="lr_table")
        return list(ev.selection.rows) if ev is not None else []
    except TypeError:   # bahut purana Streamlit
        st.dataframe(df, use_container_width=True, hide_index=True)
        return []


def _lr_pick_ui(shown, sel):
    """List click ya LR number se ek LR chunein; kuch na chuna ho to None."""
    j1, _j2 = st.columns([3, 1])
    jn = j1.text_input("Ya LR number likhein", key="lr_jump", placeholder="LR number").strip().upper()
    if jn:
        hit = [i for i, r in enumerate(shown) if str(r.get("lr_no", "")).strip().upper() == jn]
        if hit:
            pick = hit[0]
        else:
            j1.caption("Ye LR number list mein nahi mila.")
            return None
    elif sel and sel[0] < len(shown):
        pick = sel[0]
    else:
        st.info("Upar list mein LR par click karein (ya LR number likhein).")
        return None
    r_ = shown[pick]
    st.markdown(f"**Chuna gaya LR: {r_.get('lr_no', '')}** | {r_.get('date', '')} | {r_.get('consignor', '')} ➜ {r_.get('consignee', '')}")
    return pick


if page == "Saved LR":
    st.caption("Storage: " + storage_mode())
    try:
        rows = lr_all()
    except Exception as e:
        rows = []
        st.error(f"Saved LR nahi mil paye: {e}")
    if not rows:
        st.info("Abhi koi LR save nahi hua. PDF download karte hi LR apne aap save ho jaata hai.")
    else:
        q = st.text_input("🔎 Khojein (LR number, party, truck, city...)", key="lr_q").strip().lower()
        def _line(r):
            return " ".join(str(r.get(k, "")) for k in ("lr_no", "consignor", "consignee", "frm", "to", "truck", "invoice", "eway", "consignor_ph", "consignee_ph", "driver")).lower()
        shown = [r for r in rows if q in _line(r)] if q else rows
        def _dd(x):
            try:
                return dt.date.fromisoformat(str(x)).strftime("%d-%m-%Y")
            except ValueError:
                return str(x)
        df = pd.DataFrame([{"LR No": r["lr_no"], "Date": _dd(r["date"]), "Consignor": r["consignor"], "Consignee": r["consignee"],
                            "From": r["frm"], "To": r["to"], "Truck": r["truck"], "Weight": wtxt(r), "Type": r["ftype"], "LR Total": inr(lr_total(r)),
                            "Advance": r["advance"], "Invoice": r["invoice"],
                            "Bill No": (r.get("bill") or r.get("billed_in") or {}).get("inv_no", "")} for r in shown])
        _sel_rows = _lr_table(df)
        if shown:
            idx = _lr_pick_ui(shown, _sel_rows)
            if idx is not None:
                e1, e2 = st.columns(2)
                e1.button("✏️ Ye LR edit karein / PDF dobara banayein", type="primary", use_container_width=True,
                          on_click=edit_lr_cb, args=(shown[idx],))
                e2.button("🧾 Bill dekhein" if (shown[idx].get("bill") or shown[idx].get("billed_in")) else "🧾 Is LR ka Bill banayein", use_container_width=True,
                          on_click=open_bill_cb, args=(shown[idx]["lr_no"],))
                copy_choice("ncopy_saved")
                p1, p2 = st.columns(2)
                with p1:
                    try:
                        print_button(make_pdf(shown[idx]), f"🖨️ LR {shown[idx]['lr_no']} Print", "slr")
                    except Exception as e:
                        st.caption(f"LR print nahi bana: {e}")
                with p2:
                    if shown[idx].get("bill"):
                        try:
                            print_button(make_bill_pdf(shown[idx], shown[idx]["bill"]), f"🖨️ Bill {shown[idx]['bill'].get('inv_no', '')} Print", "sbill")
                        except Exception as e:
                            st.caption(f"Bill print nahi bana: {e}")
                _r = shown[idx]
                _what = "LR"
                if _r.get("bill"):
                    _what = st.radio("WhatsApp par kya bhejna hai?", ["LR", "Bill"], horizontal=True, key="wa_what")
                try:
                    if _what == "Bill":
                        wa_panel(make_bill_pdf(_r, _r["bill"]), bill_pdf_name(_r, _r["bill"]), wa_bill_msg(_r, _r["bill"]), bill_numbers_wa(_r, _r["bill"]), "sv")
                    else:
                        wa_panel(make_pdf(_r), pdf_name(_r), wa_lr_msg(_r), lr_numbers_wa(_r), "sv")
                except Exception as e:
                    st.caption(f"WhatsApp ke liye PDF nahi bani: {e}")
        else:
            st.warning("Koi LR nahi mila.")
        st.download_button("⬇️ Excel/CSV", df.to_csv(index=False).encode("utf-8-sig"), "lr_list.csv", "text/csv")

if page == "Company Details":
    st.caption("Ye details LR ke PDF mein upar chhapti hain. Badalkar Save karein.")
    FIELDS = [("COMPANY_NAME", "Company ka naam", ""), ("COMPANY_ADDRESS", "Poora address (har line alag)", ""), ("GSTIN", "GSTIN", ""),
              ("MOBILES", "Mobile numbers (comma se alag)", ""), ("EMAIL", "Email", ""), ("WEBSITE", "Website", ""),
              ("LR_PREFIX", "LR / Docket number ka prefix (jaise SNP/2026-27/)", "LR"), ("LR_START", "Is prefix ka pehla number", "1"),
              ("BILL_PREFIX", "Bill number ka prefix", "INV/"), ("BILL_START", "Pehla bill number (is software se banne wala)", "1"),
              ("LR_COPIES", "LR ki naam wali copies (comma se alag)", "CONSIGNEE COPY,CONSIGNOR COPY,DRIVER COPY,TRANSPORTER COPY"),
              ("BILL_COPIES", "Bill ki copies (comma se alag, jaise ORIGINAL FOR RECIPIENT,DUPLICATE FOR TRANSPORTER)", "ORIGINAL FOR RECIPIENT"),
              ("APP_URL", "App ka online link (jaise https://xxxx.streamlit.app) - Supabase ke saath online chalne par QR aur WhatsApp message mein LR ka link jaata hai", ""),
              ] + BANK_FIELDS
    with st.form("company"):
        vals = {k: (st.text_area if k == "COMPANY_ADDRESS" else st.text_input)(lab, value=cfg(k, dflt), key="cfg_" + k) for k, lab, dflt in FIELDS}
        logo = st.file_uploader("Logo (png/jpg) - LR ke upar-baayen kone mein lagega", type=["png", "jpg", "jpeg"])
        sign_up = st.file_uploader("Stamp + signature (png/jpg) - LR aur bill par Authorized Signatory par lagega", type=["png", "jpg", "jpeg"])
        if st.form_submit_button("💾 Save Company Details", use_container_width=True):
            try:
                settings_save({k: v.strip() for k, v in vals.items()})
                if logo is not None:
                    open(LOGO, "wb").write(prep_png(logo.getvalue(), max_w=420))
                if sign_up is not None:
                    open(SIGN, "wb").write(prep_png(sign_up.getvalue(), ink=(20, 50, 200), max_w=700))
            except Exception as e:
                st.error(f"Save nahi hua: {e}")
            else:
                st.success("Save ho gaya. Ab se PDF mein ye details aayengi.")
    cc1, cc2 = st.columns(2)
    if os.path.exists(LOGO):
        cc1.image(LOGO, width=90, caption="Current logo")
    if os.path.exists(SIGN):
        cc2.image(SIGN, width=140, caption="Current stamp + signature")

st.session_state.pop("_defer", None)   # na chala ho to agli baar mat chalao
