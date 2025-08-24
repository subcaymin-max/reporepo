import re, time, random
import requests
import html5lib
import elementpath
from xml.etree import ElementTree as ET
from urllib.parse import urlparse, urlunparse
import phonenumbers
from typing import Dict, Any, List, Optional

from src.storage import load_yaml_defaults, get_all_xpaths_for_site

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

def fetch(url: str) -> Optional[str]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code == 200 and resp.text:
            return resp.text
    except Exception:
        return None
    return None

def strip_namespaces(elem: ET.Element):
    for el in elem.iter():
        if '}' in el.tag:
            el.tag = el.tag.split('}', 1)[1]
        for k in list(el.attrib.keys()):
            if '}' in k:
                v = el.attrib.pop(k)
                el.attrib[k.split('}', 1)[1]] = v

def to_doc(html_text: str) -> Optional[ET.Element]:
    try:
        root = html5lib.parse(html_text, treebuilder="etree")
        strip_namespaces(root)
        return root
    except Exception:
        return None

def norm_ws(s: str) -> str:
    return re.sub(r"\\s+", " ", (s or "").strip())

def normalize_phone(s: str) -> str:
    s = (s or "").strip()
    try:
        p = phonenumbers.parse(s, "US")
        if phonenumbers.is_valid_number(p):
            return phonenumbers.format_number(p, phonenumbers.PhoneNumberFormat.NATIONAL)
    except Exception:
        pass
    digits = re.sub(r"\\D+", "", s)
    return digits

def canonical_href(h: str) -> str:
    if not h:
        return ""
    try:
        u = urlparse(h.strip())
        return urlunparse((u.scheme, u.netloc, u.path, "", "", ""))
    except Exception:
        return h.strip()

def element_string_value(node: ET.Element) -> str:
    parts = []
    def _walk(n):
        if n.text:
            parts.append(n.text)
        for c in list(n):
            _walk(c)
            if c.tail:
                parts.append(c.tail)
    _walk(node)
    return norm_ws("".join(parts))

def xpath_select(doc: ET.Element, xpath: str) -> List[Any]:
    try:
        return list(elementpath.select(doc, xpath))
    except Exception:
        return []

def extract_first(doc: ET.Element, xpath: str) -> str:
    nodes = xpath_select(doc, xpath)
    if not nodes:
        return ""
    n = nodes[0]
    if isinstance(n, ET.Element):
        return element_string_value(n)
    return norm_ws(str(n))

def extract_anchor(doc: ET.Element, xpath: str) -> Dict[str, str]:
    nodes = xpath_select(doc, xpath)
    if not nodes:
        return {"anchor": "", "href": ""}
    n = nodes[0]
    if isinstance(n, ET.Element):
        anchor_text = element_string_value(n)
        href = canonical_href(n.get("href",""))
        return {"anchor": anchor_text, "href": href}
    return {"anchor": norm_ws(str(n)), "href": ""}

def choose_yelp_page_type(doc, yelp_defaults: Dict[str, Any]) -> Dict[str, Any]:
    page_types = yelp_defaults.get("page_types", [])
    for pt in page_types:
        det = pt.get("detect")
        if not det:
            continue
        found = xpath_select(doc, det)
        if found:
            return pt
    return page_types[0] if page_types else {}

def select_xpath_list(site: str, field: str, doc) -> List[Dict[str, Any]]:
    db_map = get_all_xpaths_for_site(site)
    if field in (db_map or {}):
        return sorted(db_map[field], key=lambda x: x.get("priority", 999999))
    d = load_yaml_defaults() or {}
    if site == "yelp":
        yelp_d = d.get("yelp", {})
        pt = choose_yelp_page_type(doc, yelp_d)
        fields = pt.get("fields", {})
        return fields.get(field, [])
    else:
        site_d = (d.get(site, {}) or {})
        return site_d.get(field, [])

def extract_field(site: str, field: str, doc) -> Dict[str, Any]:
    items = select_xpath_list(site, field, doc)
    if field == "website":
        for it in items:
            res = extract_anchor(doc, it.get("xpath",""))
            if res.get("anchor") or res.get("href"):
                return res
        return {"anchor": "", "href": ""}
    else:
        for it in items:
            val = extract_first(doc, it.get("xpath",""))
            if val:
                return {"value": val}
        return {"value": ""}

def compare(field: str, extracted: Dict[str, Any], ssot: Dict[str, str]) -> bool:
    if field == "phone":
        return normalize_phone(extracted.get("value","")) == normalize_phone(ssot.get("phone",""))
    if field == "website":
        return canonical_href(extracted.get("href","")) == canonical_href(ssot.get("website",""))
    if field == "address":
        a = re.sub(r"[,\\n]", " ", extracted.get("value","")).lower().strip()
        b = re.sub(r"[,\\n]", " ", ssot.get("address","")).lower().strip()
        return re.sub(r"\\s+", " ", a) == re.sub(r"\\s+", " ", b)
    if field == "name":
        return extracted.get("value","").strip().lower() == (ssot.get("name","").strip().lower())
    if field == "hours":
        A = re.sub(r"\\s+", " ", extracted.get("value","").lower().strip())
        B = re.sub(r"\\s+", " ", (ssot.get("hours","") or "").lower().strip())
        return (A == B) if (A or B) else False
    return False

def scrape_url(url: str):
    html_text = fetch(url)
    if not html_text:
        return None
    return to_doc(html_text)

def scan_client(client: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    ssot = {
        "name": client.get("ssot_name",""),
        "address": client.get("ssot_address",""),
        "phone": client.get("ssot_phone",""),
        "website": client.get("ssot_website",""),
        "hours": client.get("ssot_hours",""),
    }
    site_urls = {
        "google": client.get("url_google",""),
        "apple": client.get("url_apple",""),
        "bing": client.get("url_bing",""),
        "yelp": client.get("url_yelp",""),
        "yahoo": client.get("url_yahoo",""),
    }

    out: Dict[str, Dict[str, Any]] = {}
    for site, url in site_urls.items():
        site_data = { "name": {}, "address": {}, "phone": {}, "website": {}, "hours": {} }
        if not url:
            out[site] = site_data
            continue
        time.sleep(random.uniform(0.8, 1.8))
        doc = scrape_url(url)
        if doc is None:
            out[site] = site_data
            continue
        for field in ["name","address","phone","website","hours"]:
            extracted = extract_field(site, field, doc)
            site_data[field] = extracted
            try:
                site_data[field]["match"] = compare(field, extracted, ssot)
            except Exception:
                site_data[field]["match"] = False
        out[site] = site_data
    return out

def test_xpath_on_url(url: str, xpath: str, field: str):
    doc = scrape_url(url)
    if doc is None:
        return {"ok": False, "error": "Failed to fetch or parse HTML"}
    if field == "website":
        res = extract_anchor(doc, xpath)
        return {"ok": True, "result": res}
    else:
        val = extract_first(doc, xpath)
        return {"ok": True, "result": {"value": val}}
