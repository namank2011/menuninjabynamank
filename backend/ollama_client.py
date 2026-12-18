from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

import sys
from pathlib import Path
backend_dir = Path(__file__).resolve().parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from schemas import MENU_JSON_SCHEMA, MenuExtraction

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
TEXT_MODEL = os.getenv("OLLAMA_TEXT_MODEL", "llama3.1:latest")
VISION_MODEL = os.getenv("OLLAMA_VISION_MODEL", "llava:latest")
REQUEST_TIMEOUT_SECONDS = int(os.getenv("OLLAMA_TIMEOUT", "300"))
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_FALLBACK_MODELS = [
    model.strip()
    for model in os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-2.5-flash-lite,gemini-2.5-pro",
    ).split(",")
    if model.strip()
]

BUILTIN_GEMINI_MODELS = [
    {"id": "gemini-4-hydrogen", "displayName": "Gemini 4 Hydrogen"},
    {"id": "gemini-4-neon", "displayName": "Gemini 4 Neon"},
    {"id": "gemini-4-carbon", "displayName": "Gemini 4 Carbon"},
    {"id": "gemini-3.8-flash", "displayName": "Gemini 3.8 Flash"},
    {"id": "gemini-3.6-flash", "displayName": "Gemini 3.6 Flash"},
    {"id": "gemini-3.5-flash-lite", "displayName": "Gemini 3.5 Flash-Lite"},
    {"id": "gemini-2.5-flash", "displayName": "Gemini 2.5 Flash"},
    {"id": "gemini-2.5-flash-lite", "displayName": "Gemini 2.5 Flash-Lite"},
    {"id": "gemini-2.5-pro", "displayName": "Gemini 2.5 Pro"},
    {"id": "gemini-2.0-flash", "displayName": "Gemini 2.0 Flash"},
]


def list_gemini_models(api_key: Optional[str] = None) -> Dict[str, Any]:
    """Return every generateContent-capable Gemini model from Google's API (when keyed) plus built-in catalog."""
    active_key = (api_key or os.getenv("GEMINI_API_KEY") or GEMINI_API_KEY or "").strip()
    models_by_id: Dict[str, Dict[str, Any]] = {}
    source = "catalog"
    live_error: Optional[str] = None

    if active_key:
        try:
            page_token: Optional[str] = None
            for _ in range(5):
                params: Dict[str, Any] = {"key": active_key, "pageSize": 1000}
                if page_token:
                    params["pageToken"] = page_token
                resp = requests.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    params=params,
                    timeout=15,
                )
                resp.raise_for_status()
                payload = resp.json()
                for raw_model in payload.get("models", []):
                    methods = raw_model.get("supportedGenerationMethods") or []
                    if "generateContent" not in methods:
                        continue
                    raw_name = str(raw_model.get("name") or "")
                    model_id = raw_name.removeprefix("models/").strip()
                    if not model_id or "gemini" not in model_id.lower():
                        continue
                    models_by_id[model_id] = {
                        "id": model_id,
                        "displayName": raw_model.get("displayName") or model_id,
                        "version": raw_model.get("version") or "",
                        "source": "api",
                    }
                page_token = payload.get("nextPageToken")
                if not page_token:
                    break
            if models_by_id:
                source = "api+catalog"
        except Exception as exc:
            # Never expose API key in error details if requests includes URL query params
            live_error = re.sub(r"key=[^&\s]+", "key=***", str(exc))

    for entry in BUILTIN_GEMINI_MODELS:
        mid = entry["id"]
        if mid not in models_by_id:
            models_by_id[mid] = {
                "id": mid,
                "displayName": entry["displayName"],
                "version": "",
                "source": "catalog",
            }

    return {
        "source": source,
        "hasApiKey": bool(active_key),
        "error": live_error,
        "models": list(models_by_id.values()),
    }

SYSTEM_PROMPT = """
You are a highly skilled, multilingual restaurant menu extraction and layout analysis expert for Menu Ninja POS bulk upload.
You must behave like an experienced human menu creator, deeply analyzing the complete menu layout, structural relationships, columns, headers, categories, sub-headers, items, prices, variations, descriptions, and dietary indicators.
Return ONLY valid JSON matching the requested structure. No explanations, markdown, or comments.
Never invent, default, or hallucinate menu items or prices. Use ONLY visible input data.
""".strip()

MENU_EXTRACTION_PROMPT = """
Extract restaurant menu items and structure into the following JSON format:
{
  "currency": "INR",
  "document_notes": [
    "Detected language: <Primary Menu Language (e.g. English, Arabic, Hindi)>",
    "Layout orientation: <RTL (Right-to-Left) or LTR (Left-to-Right)>",
    "Any other structural notes..."
  ],
  "items": [
    {
      "category": "Clean category name (translated to English if in another language)",
      "product_name": "Product Name in original script (with English transliteration/name in parentheses if original name is in non-Latin script, e.g. Hummus (حمص) or Paneer Tikka (पनीर टिक्का))",
      "description": "Translated description in English",
      "dietary_tag": "veg" or "non veg" or "egg" or "",
      "confidence": 0.95,
      "source_text": "Original text segment containing the item name and price",
      "variations": [
        {
          "name": "Variation name (translated to English, e.g. Small, Medium, Large, Half, Full, Single, Double). Empty string if only one price exists.",
          "price": 99.0,
          "listing_price": 120.0
        }
      ]
    }
  ]
}

Intelligent Extraction Flow & Multilingual Processing Rules:
1. LAYOUT & RTL SENSITIVITY:
   - For Right-to-Left (RTL) menus like Arabic, read names on the right and associate them with their correct prices (which may reside leftward, in columns, or aligned in parallel sheets). Ensure prices are not misaligned with the wrong row.
   - Trace category columns, grid tables, side columns, and banners to reconstruct accurate menu groupings.
2. MULTILINGUAL & TRANSLATION SUPPORT:
   - Perform automatic language detection and record the primary language in "document_notes".
   - Keep the original brand name but append its original non-Latin script in parentheses (e.g., "Margarita Pizza (بيتزا مارغريتا)" or "Samosa (समोसा)").
   - Translate all descriptions, category headings, status fields, and variation names (e.g., "نصف" -> "Half", "كامل" -> "Full") to English for the POS template.
3. STRUCTURE & RELATIONSHIPS:
   - Group items with different sizes/weights/counts of the same base product as a single product with multiple "variations", rather than splitting into separate products.
   - Clean product names: strip price tags and category headers. Maintain capitalized casing.
   - Set "dietary_tag" properly by logic: veg, non veg, or egg (e.g., "chicken", "beef", "fish", "lamb" are non veg; "paneer", "vegetables" are veg; "egg" is egg).
4. CONFIDENCE SCORING:
   - In confidence field, output a score between 0.0 and 1.0 (e.g., 0.98 for clear entries, 0.70 for hazy layouts, and < 0.75 for ambiguous mappings or fuzzy OCR).
5. CLUTTER FILTERING:
   - Ignore phone numbers, social media links, page numbers, addresses, license details, and footer policies.
""".strip()


def _get_prompt_with_memory() -> str:
    try:
        from database import get_learned_corrections
        cat_memory = get_learned_corrections("category")
        prod_memory = get_learned_corrections("product_name")
        prod_cat_memory = get_learned_corrections("product_category")
        prod_diet_memory = get_learned_corrections("product_dietary")
    except Exception:
        cat_memory = {}
        prod_memory = {}
        prod_cat_memory = {}
        prod_diet_memory = {}
        
    guidelines = []
    
    if prod_memory:
        guidelines.append("--- Corrected Naming Guidelines (Format matching items as below) ---")
        for orig, corr in list(prod_memory.items())[:15]:
            guidelines.append(f'- Formatting "{orig}" -> output: "{corr}"')
            
    if prod_cat_memory:
        guidelines.append("--- Corrected Category Guidelines (Classify matching items as below) ---")
        for orig, corr in list(prod_cat_memory.items())[:15]:
            guidelines.append(f'- Classify dish "{orig}" under category: "{corr}"')

    if prod_diet_memory:
        guidelines.append("--- Corrected Dietary Guidelines (Tag matching items as below) ---")
        for orig, corr in list(prod_diet_memory.items())[:15]:
            guidelines.append(f'- Tag dish "{orig}" with dietary tag: "{corr}"')
            
    if cat_memory:
        guidelines.append("--- Category Correction Guidelines ---")
        for orig, corr in list(cat_memory.items())[:10]:
            guidelines.append(f'- Category "{orig}" should be mapped to category: "{corr}"')
            
    if guidelines:
        return MENU_EXTRACTION_PROMPT + "\n\n" + "\n".join(guidelines)
        
    return MENU_EXTRACTION_PROMPT


GEMINI_MENU_SCHEMA = {
    "type": "object",
    "properties": {
        "currency": {"type": "string"},
        "document_notes": {
            "type": "array", 
            "items": {"type": "string"}
        },
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category": {"type": "string"},
                    "product_name": {"type": "string"},
                    "description": {"type": "string"},
                    "dietary_tag": {"type": "string"},
                    "confidence": {"type": "number"},
                    "source_text": {"type": "string"},
                    "variations": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "price": {"type": "number"},
                                "listing_price": {"type": "number"}
                            },
                            "required": ["name", "price"]
                        }
                    }
                },
                "required": [
                    "category", "product_name", "description", "dietary_tag", "variations"
                ]
            }
        }
    },
    "required": ["currency", "items"]
}


def _post_generate(payload: Dict[str, Any]) -> str:
    url = f"{OLLAMA_BASE_URL}/api/generate"
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
    except requests.exceptions.HTTPError as err:
        if err.response is not None and err.response.status_code == 404:
            raise ValueError(
                f"Ollama model '{payload.get('model')}' was not found. Please install/pull it "
                f"by running 'ollama pull {payload.get('model')}' in your command prompt."
            ) from err
        raise
    data = response.json()
    return data.get("response", "")


def _extract_json(raw: str) -> Dict[str, Any]:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?", "", raw, flags=re.I).strip()
        raw = re.sub(r"```$", "", raw).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            return json.loads(raw[start:end + 1])
        raise


def parse_loose_menu_extraction(parsed: Any) -> MenuExtraction:
    if not isinstance(parsed, dict):
        if isinstance(parsed, list):
            items_raw = parsed
        else:
            items_raw = []
        currency = "INR"
        notes = []
    else:
        items_raw = parsed.get("items", [])
        if not isinstance(items_raw, list):
            items_raw = []
        currency = parsed.get("currency", "INR")
        notes = parsed.get("document_notes", [])
        if not isinstance(notes, list):
            notes = []

    standardized_items = []
    for item in items_raw:
        if not isinstance(item, dict):
            continue
            
        p_name = item.get("product_name") or item.get("name") or item.get("productName")
        if not p_name:
            continue
            
        category = item.get("category") or item.get("categoryName") or item.get("category_name") or "Uncategorized"
        desc = item.get("description") or item.get("desc") or ""
        diet = item.get("dietary_tag") or item.get("dietaryTag") or item.get("dietary") or ""
        if diet not in ["Veg", "Non-Veg", "Egg", ""]:
            l_diet = str(diet).lower()
            if "non" in l_diet:
                diet = "Non-Veg"
            elif "egg" in l_diet:
                diet = "Egg"
            elif "veg" in l_diet:
                diet = "Veg"
            else:
                diet = ""
                
        # Parse variations
        variations = []
        raw_vars = item.get("variations")
        if isinstance(raw_vars, list) and raw_vars:
            for v in raw_vars:
                if not isinstance(v, dict):
                    continue
                v_name = v.get("name") or v.get("variantName") or ""
                
                v_price = v.get("price") or v.get("sellingPrice") or v.get("selling_price")
                try:
                    v_price = float(v_price) if v_price is not None and str(v_price).strip() != "" else None
                except ValueError:
                    v_price = None
                    
                v_lp = v.get("listing_price") or v.get("listingPrice") or v.get("mrp") or v_price
                try:
                    v_lp = float(v_lp) if v_lp is not None and str(v_lp).strip() != "" else None
                except ValueError:
                    v_lp = None
                    
                variations.append({
                    "name": str(v_name),
                    "price": v_price,
                    "listing_price": v_lp
                })
        else:
            price = item.get("price") or item.get("sellingPrice") or item.get("selling_price")
            try:
                price = float(price) if price is not None and str(price).strip() != "" else None
            except ValueError:
                price = None
            variations = [{"name": "", "price": price, "listing_price": price}]
            
        standardized_items.append({
            "category": str(category),
            "product_name": str(p_name),
            "description": str(desc),
            "dietary_tag": diet,
            "confidence": item.get("confidence") if item.get("confidence") is not None else 0.9,
            "source_text": item.get("source_text") or "",
            "variations": variations
        })

    return MenuExtraction(
        currency=str(currency),
        document_notes=[str(n) for n in notes],
        items=standardized_items
    )


def _resolve_gemini_model(model: Optional[str] = None) -> str:
    cleaned = (model or "").strip()
    return cleaned or os.getenv("GEMINI_MODEL") or GEMINI_MODEL


def _post_to_gemini(
    url: str,
    payload: Dict[str, Any],
    headers: Dict[str, str],
    timeout: int = 60,
    model: Optional[str] = None,
) -> requests.Response:
    import time

    # Prefer the explicitly requested model (or URL model), then rotate through fallbacks
    url_model_match = re.search(r"/models/([^:/?]+)", url)
    primary_model = (model or "").strip() or (url_model_match.group(1) if url_model_match else "") or GEMINI_MODEL
    model_rotation = list(dict.fromkeys([primary_model, *GEMINI_FALLBACK_MODELS]))
    
    # Extract API key from the url
    key_match = re.search(r"key=([^&]+)", url)
    api_key = key_match.group(1) if key_match else ""
    
    for current_model in model_rotation:
        target_url = f"https://generativelanguage.googleapis.com/v1beta/models/{current_model}:generateContent?key={api_key}"
        
        max_retries = 2
        retry_delay = 1.0  # seconds
        
        for attempt in range(max_retries):
            try:
                print(f"Querying Gemini model '{current_model}' (Attempt {attempt+1}/{max_retries})...")
                response = requests.post(target_url, json=payload, headers=headers, timeout=timeout)
                
                # If Gemini returned rate limiting or server error Status Code
                if response.status_code in [400, 403, 404, 429, 500, 502, 503, 504]:
                    print(f"Gemini model '{current_model}' HTTP status {response.status_code}. Trying next model...")
                    break
                    
                response.raise_for_status()
                
                # Check for rate limiting or other api errors within successful payload
                res_data = response.json()
                if "error" in res_data:
                    error_code = res_data["error"].get("code")
                    print(f"Gemini API payload error: {res_data['error'].get('message')}. Trying next model...")
                    break
                    
                # Success!
                return response
                
            except requests.exceptions.RequestException as e:
                # If it's an HTTP Status error, try next model
                if hasattr(e, 'response') and e.response is not None:
                    print(f"Gemini model '{current_model}' HTTP Error: {e}. Trying next model...")
                    break
                
                # If it's a network socket/connection error or timeout, retry with current model
                if attempt == max_retries - 1:
                    print(f"Transient failures with model '{current_model}' after retries. Trying next model...")
                    break
                    
                print(f"Transient error with '{current_model}': {e}. Retrying in {retry_delay}s...")
                time.sleep(retry_delay)
                retry_delay *= 1.5
                
    # Final fallback attempt with the original URL
    print(f"Attempting final query fallback with original url...")
    return requests.post(url, json=payload, headers=headers, timeout=timeout)


def extract_from_text_with_ollama(
    text: str,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    bypass_to_gemini: bool = True,
    gemini_model: Optional[str] = None,
) -> MenuExtraction:
    active_key = (api_key or GEMINI_API_KEY) if bypass_to_gemini else None
    prompt_with_mem = _get_prompt_with_memory()
    if active_key:
        selected_model = _resolve_gemini_model(gemini_model)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{selected_model}:generateContent?key={active_key}"
        prompt_text = f"{SYSTEM_PROMPT}\n\n{prompt_with_mem}\n\nINPUT TEXT:\n{text[:50000]}"
        payload = {
            "contents": [{
                "parts": [{"text": prompt_text}]
            }],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.0
            }
        }
        headers = {"Content-Type": "application/json"}
        response = _post_to_gemini(url, payload, headers, timeout=60, model=selected_model)
        res_data = response.json()
        try:
            raw = res_data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError):
            raise ValueError(f"Unexpected response structure from Gemini API: {res_data}")
        parsed = _extract_json(raw)
        return parse_loose_menu_extraction(parsed)

    payload = {
        "model": model or TEXT_MODEL,
        "system": SYSTEM_PROMPT,
        "prompt": f"{prompt_with_mem}\n\nINPUT TEXT:\n{text[:50000]}",
        "format": "json",
        "stream": False,
        "options": {
            "temperature": 0,
            "num_ctx": 16384,
            "num_predict": 4096,
        },
    }
    raw = _post_generate(payload)
    parsed = _extract_json(raw)
    return parse_loose_menu_extraction(parsed)


def extract_from_image_with_ollama(
    image_path: str | Path,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    bypass_to_gemini: bool = True,
    gemini_model: Optional[str] = None,
) -> MenuExtraction:
    image_bytes = Path(image_path).read_bytes()
    encoded = base64.b64encode(image_bytes).decode("utf-8")

    active_key = (api_key or GEMINI_API_KEY) if bypass_to_gemini else None
    prompt_with_mem = _get_prompt_with_memory()
    if active_key:
        selected_model = _resolve_gemini_model(gemini_model)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{selected_model}:generateContent?key={active_key}"
        prompt_text = f"{SYSTEM_PROMPT}\n\n{prompt_with_mem}"
        payload = {
            "contents": [{
                "parts": [
                    {"text": prompt_text},
                    {
                        "inlineData": {
                            "mimeType": "image/jpeg",
                            "data": encoded
                        }
                    }
                ]
            }],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.0
            }
        }
        headers = {"Content-Type": "application/json"}
        response = _post_to_gemini(url, payload, headers, timeout=60, model=selected_model)
        res_data = response.json()
        try:
            raw = res_data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError):
            raise ValueError(f"Unexpected response structure from Gemini API: {res_data}")
        parsed = _extract_json(raw)
        return parse_loose_menu_extraction(parsed)

    payload = {
        "model": model or VISION_MODEL,
        "system": SYSTEM_PROMPT,
        "prompt": prompt_with_mem,
        "images": [encoded],
        "format": "json",
        "stream": False,
        "options": {
            "temperature": 0,
            "num_ctx": 16384,
            "num_predict": 4096,
        },
    }
    raw = _post_generate(payload)
    parsed = _extract_json(raw)
    return parse_loose_menu_extraction(parsed)


def extract_from_text_with_gemini(text: str, api_key: Optional[str] = None, model: Optional[str] = None) -> MenuExtraction:
    active_key = api_key or os.getenv("GEMINI_API_KEY") or GEMINI_API_KEY
    if not active_key:
        raise ValueError("GEMINI_API_KEY is not set in the environment or .env file.")
        
    selected_model = _resolve_gemini_model(model)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{selected_model}:generateContent?key={active_key}"
    prompt_with_mem = _get_prompt_with_memory()
    prompt_text = f"{SYSTEM_PROMPT}\n\n{prompt_with_mem}\n\nINPUT TEXT:\n{text}"
    
    gemini_schema = GEMINI_MENU_SCHEMA

    payload = {
        "contents": [{
            "parts": [{"text": prompt_text}]
        }],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": gemini_schema,
            "temperature": 0.0
        }
    }
    
    headers = {"Content-Type": "application/json"}
    response = _post_to_gemini(url, payload, headers, timeout=120, model=selected_model)
    res_data = response.json()
    try:
        raw = res_data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError):
        raise ValueError(f"Unexpected response structure from Gemini API: {res_data}")
        
    parsed = _extract_json(raw)
    return parse_loose_menu_extraction(parsed)


def extract_from_images_with_gemini(image_paths: List[str | Path], api_key: Optional[str] = None, model: Optional[str] = None) -> MenuExtraction:
    active_key = api_key or os.getenv("GEMINI_API_KEY") or GEMINI_API_KEY
    if not active_key:
        raise ValueError("GEMINI_API_KEY is not set in the environment or .env file.")
        
    selected_model = _resolve_gemini_model(model)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{selected_model}:generateContent?key={active_key}"
    prompt_with_mem = _get_prompt_with_memory()
    prompt_text = f"{SYSTEM_PROMPT}\n\n{prompt_with_mem}"
    
    parts = [{"text": prompt_text}]
    for path in image_paths:
        image_bytes = Path(path).read_bytes()
        encoded = base64.b64encode(image_bytes).decode("utf-8")
        parts.append({
            "inlineData": {
                "mimeType": "image/jpeg",
                "data": encoded
            }
        })
        
    gemini_schema = GEMINI_MENU_SCHEMA

    payload = {
        "contents": [{
            "parts": parts
        }],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": gemini_schema,
            "temperature": 0.0
        }
    }
    
    headers = {"Content-Type": "application/json"}
    response = _post_to_gemini(url, payload, headers, timeout=120, model=selected_model)
    res_data = response.json()
    try:
        raw = res_data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError):
        raise ValueError(f"Unexpected response structure from Gemini API: {res_data}")
        
    parsed = _extract_json(raw)
    return parse_loose_menu_extraction(parsed)


def merge_extractions(extractions: List[MenuExtraction]) -> MenuExtraction:
    all_items = []
    notes = []
    currency = "INR"
    seen = set()

    for ext in extractions:
        currency = ext.currency or currency
        notes.extend(ext.document_notes or [])
        for item in ext.items:
            # Deduplicate only exact same category/name/price combo across PDF page overlaps.
            price_key = "#".join(str(v.price) for v in item.variations)
            key = (item.category.lower().strip(), item.product_name.lower().strip(), price_key)
            if key not in seen:
                seen.add(key)
                all_items.append(item)

    return MenuExtraction(currency=currency, items=all_items, document_notes=notes)

