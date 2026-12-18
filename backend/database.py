import os
import secrets
import sqlite3
import json
import uuid
import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional

IS_VERCEL = os.getenv("VERCEL") or os.getenv("VERCEL_ENV")
if IS_VERCEL:
    DB_FILE = Path("/tmp") / "shopverse_agent.db"
else:
    DB_FILE = Path(__file__).resolve().parent.parent / "outputs" / "shopverse_agent.db"
DATABASE_URL = os.getenv("DATABASE_URL")

def get_db_connection():
    if DATABASE_URL and ("postgresql" in DATABASE_URL or "postgres" in DATABASE_URL):
        try:
            import psycopg2
            # Set a 5-second timeout on connections to prevent hanging on startup
            return psycopg2.connect(DATABASE_URL, connect_timeout=5)
        except Exception as e:
            print(f"[Error] Failed to connect to PostgreSQL: {e}. Falling back to SQLite.")
    
    try:
        DB_FILE.parent.mkdir(exist_ok=True)
    except Exception:
        pass
    return sqlite3.connect(str(DB_FILE))

def init_db():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
    except Exception as e:
        print(f"[Critical Error] Failed to establish initial database connection: {e}. Falling back to SQLite.")
        try:
            conn = sqlite3.connect("shopverse_agent.db")
            cursor = conn.cursor()
        except Exception as ex:
            print(f"[Fatal] Backup SQLite also failed: {ex}")
            return

    is_postgres = False
    try:
        # Check if the connection is postgres
        is_postgres = hasattr(conn, 'closed') and not hasattr(conn, 'row_factory')
    except Exception:
        pass

    def run_ddl(sql: str):
        try:
            if is_postgres:
                sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
                sql = sql.replace("REAL", "DOUBLE PRECISION")
            cursor.execute(sql)
            if is_postgres:
                conn.commit()
        except Exception as ddl_err:
            print(f"[DDL Error] Failed executing statement: {sql[:100]}... Error: {ddl_err}")
            # Try to roll back to keep connection active
            try:
                conn.rollback()
            except Exception:
                pass
        
    # Drafts Table
    run_ddl("""
    CREATE TABLE IF NOT EXISTS drafts (
        id TEXT PRIMARY KEY,
        business_name TEXT,
        created_at TEXT,
        updated_at TEXT,
        defaults TEXT,  -- JSON string of default values
        files TEXT,     -- JSON list of uploaded file metadata
        status TEXT,    -- 'Draft', 'Approved'
        created_by TEXT -- email of the user who created this draft
    )
    """)

    # Migration: add created_by column if missing (for existing databases)
    try:
        cursor.execute("SELECT created_by FROM drafts LIMIT 1")
        if is_postgres:
            conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        run_ddl("ALTER TABLE drafts ADD COLUMN created_by TEXT")
        # Backfill existing drafts to configured admin
        try:
            default_owner = os.getenv("SUPER_ADMIN_EMAIL", "admin@menuninja.local").strip().lower()
            if is_postgres:
                cursor.execute("UPDATE drafts SET created_by = %s WHERE created_by IS NULL", (default_owner,))
                conn.commit()
            else:
                cursor.execute("UPDATE drafts SET created_by = ? WHERE created_by IS NULL", (default_owner,))
        except Exception:
            pass
    
    # Draft Items Table
    run_ddl("""
    CREATE TABLE IF NOT EXISTS draft_items (
        id TEXT PRIMARY KEY,
        draft_id TEXT,
        source TEXT,          -- JSON string of source info {fileName, page, rawText, confidence}
        category_name TEXT,
        product_name TEXT,
        variant_group_name TEXT,
        variations TEXT,       -- JSON list of variations [{name, sellingPrice, listingPrice, confidence}]
        description TEXT,
        dietary_tag TEXT,
        master_status TEXT,
        menu_status TEXT,
        stock_status TEXT,
        item_code TEXT,
        station TEXT,
        preparation_time TEXT,
        image_url_1 TEXT,
        image_url_2 TEXT,
        image_url_3 TEXT,
        tax_category TEXT,
        tax_type TEXT,
        tax_value REAL,
        review_status TEXT,   -- 'Not Reviewed', 'Review Required', 'Reviewed', 'Approved', 'Blocked'
        approved INTEGER,     -- 0 or 1
        FOREIGN KEY(draft_id) REFERENCES drafts(id) ON DELETE CASCADE
    )
    """)
    
    # Audit Log Table
    run_ddl("""
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        draft_id TEXT,
        timestamp TEXT,
        action TEXT,
        details TEXT,
        "user" TEXT,
        FOREIGN KEY(draft_id) REFERENCES drafts(id) ON DELETE CASCADE
    )
    """)
    
    # Learning Memory Table
    run_ddl("""
    CREATE TABLE IF NOT EXISTS learning_memory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        entry_type TEXT,
        original_val TEXT,
        corrected_val TEXT,
        frequency INTEGER DEFAULT 1,
        UNIQUE(entry_type, original_val)
    )
    """)

    # Users Table for credentials / Google Authentication whitelist
    run_ddl("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE,
        role TEXT,
        password_hash TEXT,
        is_allowed INTEGER DEFAULT 1,
        created_at TEXT
    )
    """)
    
    # POS Integration Companies Table
    run_ddl("""
    CREATE TABLE IF NOT EXISTS pos_companies (
        id TEXT PRIMARY KEY,
        company_name TEXT UNIQUE,
        api_key TEXT UNIQUE,
        output_format TEXT, -- 'shopverse', 'petpooja', 'urbanpiper', 'slickpos', 'json'
        webhook_url TEXT,
        created_at TEXT
    )
    """)

    # Migration: add pos_company_id column if missing (for existing databases)
    try:
        cursor.execute("SELECT pos_company_id FROM drafts LIMIT 1")
        if is_postgres:
            conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        run_ddl("ALTER TABLE drafts ADD COLUMN pos_company_id TEXT")

    # Ensure super admin exists (credentials configured via environment variables)
    try:
        super_admin_email = os.getenv("SUPER_ADMIN_EMAIL", "admin@menuninja.local").strip().lower()
        super_admin_password = os.getenv("SUPER_ADMIN_PASSWORD", "")

        q_check = "SELECT COUNT(*) FROM users WHERE LOWER(email) = LOWER(?)"
        q_insert = """
            INSERT INTO users (email, role, password_hash, is_allowed, created_at)
            VALUES (?, ?, ?, 1, ?)
        """
        if is_postgres:
            q_check = q_check.replace("?", "%s")
            q_insert = q_insert.replace("?", "%s")

        cursor.execute(q_check, (super_admin_email,))
        cnt = cursor.fetchone()[0]
        if is_postgres:
            conn.commit()
        if cnt == 0:
            hashed = hash_password(super_admin_password) if super_admin_password else None
            cursor.execute(q_insert, (super_admin_email, "super_admin", hashed, datetime.datetime.now().isoformat()))
            conn.commit()
            print("[Database] Super admin user successfully initialized.")
            if not super_admin_password and os.getenv("ENABLE_AUTH", "false").strip().lower() in ("1", "true", "yes", "on"):
                print(f"[Database] WARNING: ENABLE_AUTH=true but SUPER_ADMIN_PASSWORD is empty; '{super_admin_email}' cannot sign in with a password until configured.")
    except Exception as e:
        print(f"Error initializing super admin or user check: {e}")
        try:
            conn.rollback()
        except Exception:
            pass

    # Seed POS integration companies with unique per-install API keys if not present
    try:
        q_pos_check = "SELECT COUNT(*) FROM pos_companies WHERE company_name = ?"
        q_pos_insert = """
            INSERT INTO pos_companies (id, company_name, api_key, output_format, webhook_url, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """
        if is_postgres:
            q_pos_check = q_pos_check.replace("?", "%s")
            q_pos_insert = q_pos_insert.replace("?", "%s")

        defaults = [
            ("pos-1", "Petpooja", os.getenv("PETPOOJA_POS_API_KEY") or f"pos-{secrets.token_hex(12)}", "petpooja", None),
            ("pos-2", "UrbanPiper", os.getenv("URBANPIPER_POS_API_KEY") or f"pos-{secrets.token_hex(12)}", "urbanpiper", None),
            ("pos-3", "SlickPOS", os.getenv("SLICKPOS_POS_API_KEY") or f"pos-{secrets.token_hex(12)}", "slickpos", None),
            ("pos-4", "ShopVerse", os.getenv("SHOPVERSE_POS_API_KEY") or f"pos-{secrets.token_hex(12)}", "shopverse", None)
        ]
        for pid, name, key, fmt, wh in defaults:
            cursor.execute(q_pos_check, (name,))
            cnt = cursor.fetchone()[0]
            if is_postgres:
                conn.commit()
            if cnt == 0:
                cursor.execute(q_pos_insert, (pid, name, key, fmt, wh, datetime.datetime.now(datetime.timezone.utc).isoformat()))
                conn.commit()
                print(f"[Database] POS Company '{name}' seeded successfully!")
    except Exception as e:
        print(f"Error seeding POS companies: {e}")
        try:
            conn.rollback()
        except Exception:
            pass

    conn.close()


def execute_query(query: str, params: tuple = (), commit: bool = False, conn = None) -> List[tuple]:
    should_close = False
    if conn is None:
        conn = get_db_connection()
        should_close = True
        
    is_postgres = False
    try:
        is_postgres = "psycopg2" in str(type(conn))
    except Exception:
        pass
    
    if is_postgres:
        query = query.replace("?", "%s")
        
    cursor = conn.cursor()
    cursor.execute(query, params)
    result = []
    if not commit:
        result = cursor.fetchall()
    elif should_close:
        conn.commit()
            
    if should_close:
        conn.close()
    return result

def create_draft(business_name: str, defaults: Dict[str, Any], files: List[Dict[str, Any]], created_by: Optional[str] = None, pos_company_id: Optional[str] = None, conn = None) -> str:
    if not created_by:
        created_by = os.getenv("SUPER_ADMIN_EMAIL", "admin@menuninja.local").strip().lower()
    draft_id = uuid.uuid4().hex[:12]
    now = datetime.datetime.now().isoformat()
    execute_query(
        "INSERT INTO drafts (id, business_name, created_at, updated_at, defaults, files, status, created_by, pos_company_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (draft_id, business_name, now, now, json.dumps(defaults), json.dumps(files), "Draft", created_by, pos_company_id),
        commit=True,
        conn=conn
    )
    log_audit(draft_id, "CREATE_DRAFT", f"Draft created for {business_name}", user=created_by, conn=conn)
    return draft_id

def log_audit(draft_id: str, action: str, details: str, user: str = "Human Reviewer", conn = None):
    now = datetime.datetime.now().isoformat()
    execute_query(
        'INSERT INTO audit_logs (draft_id, timestamp, action, details, "user") VALUES (?, ?, ?, ?, ?)',
        (draft_id, now, action, details, user),
        commit=True,
        conn=conn
    )

def add_draft_item(draft_id: str, item: Dict[str, Any], conn = None) -> str:
    item_id = item.get("id") or uuid.uuid4().hex[:12]
    execute_query("""
        INSERT INTO draft_items (
            id, draft_id, source, category_name, product_name, variant_group_name, variations, 
            description, dietary_tag, master_status, menu_status, stock_status, 
            item_code, station, preparation_time, image_url_1, image_url_2, image_url_3, 
            tax_category, tax_type, tax_value, review_status, approved
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        item_id,
        draft_id,
        json.dumps(item.get("source", {})),
        item.get("categoryName", "Uncategorized"),
        item.get("productName", ""),
        item.get("variantGroupName", ""),
        json.dumps(item.get("variations", [])),
        item.get("description", ""),
        item.get("dietaryTag", ""),
        item.get("masterStatus", "Active"),
        item.get("menuStatus", "Active"),
        item.get("stockStatus", "Active"),
        item.get("itemCode", ""),
        item.get("station", "Kitchen"),
        item.get("preparationTime", ""),
        item.get("imageUrl1", ""),
        item.get("imageUrl2", ""),
        item.get("imageUrl3", ""),
        item.get("taxCategory", "Services"),
        item.get("taxType", "GST"),
        item.get("taxValue", 5.0) if item.get("taxValue") is not None else 5.0,
        item.get("reviewStatus", "Not Reviewed"),
        1 if item.get("approved") else 0
    ), commit=True, conn=conn)
    return item_id

def update_draft_item(draft_id: str, item_id: str, item: Dict[str, Any], user: str = "Human Reviewer", conn = None):
    # Grab the old values for audit logging
    old_rows = execute_query("SELECT category_name, product_name, variations, review_status, approved FROM draft_items WHERE id = ? AND draft_id = ?", (item_id, draft_id), conn=conn)
    
    execute_query("""
        UPDATE draft_items SET
            source = ?, category_name = ?, product_name = ?, variant_group_name = ?, variations = ?, 
            description = ?, dietary_tag = ?, master_status = ?, menu_status = ?, stock_status = ?, 
            item_code = ?, station = ?, preparation_time = ?, image_url_1 = ?, image_url_2 = ?, image_url_3 = ?, 
            tax_category = ?, tax_type = ?, tax_value = ?, review_status = ?, approved = ?
        WHERE id = ? AND draft_id = ?
    """, (
        json.dumps(item.get("source", {})),
        item.get("categoryName", "Uncategorized"),
        item.get("productName", ""),
        item.get("variantGroupName", ""),
        json.dumps(item.get("variations", [])),
        item.get("description", ""),
        item.get("dietaryTag", ""),
        item.get("masterStatus", "Active"),
        item.get("menuStatus", "Active"),
        item.get("stockStatus", "Active"),
        item.get("itemCode", ""),
        item.get("station", "Kitchen"),
        item.get("preparationTime", ""),
        item.get("imageUrl1", ""),
        item.get("imageUrl2", ""),
        item.get("imageUrl3", ""),
        item.get("taxCategory", "Services"),
        item.get("taxType", "GST"),
        item.get("taxValue", 5.0) if item.get("taxValue") is not None else 5.0,
        item.get("reviewStatus", "Not Reviewed"),
        1 if item.get("approved") else 0,
        item_id,
        draft_id
    ), commit=True, conn=conn)
    
    # Audit log if changed
    if old_rows:
        old_cat, old_name, old_vars_str, old_rev_status, old_appr = old_rows[0]
        new_cat = item.get("categoryName", "")
        new_name = item.get("productName", "")
        new_rev_status = item.get("reviewStatus", "")
        new_appr = 1 if item.get("approved") else 0
        
        changes = []
        if old_cat != new_cat:
            changes.append(f"category: {old_cat} -> {new_cat}")
        if old_name != new_name:
            changes.append(f"name: {old_name} -> {new_name}")
        if old_rev_status != new_rev_status:
            changes.append(f"status: {old_rev_status} -> {new_rev_status}")
        if old_appr != new_appr:
            changes.append(f"approved: {bool(old_appr)} -> {bool(new_appr)}")
            
        if changes:
            log_audit(draft_id, "UPDATE_ITEM", f"Updated product '{new_name}' ({item_id}): " + ", ".join(changes), user, conn=conn)

def delete_draft_item(draft_id: str, item_id: str, user: str = "Human Reviewer", conn = None):
    old_rows = execute_query("SELECT product_name FROM draft_items WHERE id = ? AND draft_id = ?", (item_id, draft_id), conn=conn)
    execute_query("DELETE FROM draft_items WHERE id = ? AND draft_id = ?", (item_id, draft_id), commit=True, conn=conn)
    if old_rows:
        log_audit(draft_id, "DELETE_ITEM", f"Deleted product '{old_rows[0][0]}' ({item_id})", user=user, conn=conn)


def get_draft(draft_id: str, conn = None) -> Optional[Dict[str, Any]]:
    rows = execute_query("SELECT id, business_name, created_at, updated_at, defaults, files, status, created_by, pos_company_id FROM drafts WHERE id = ?", (draft_id,), conn=conn)
    if not rows:
        return None
    
    row = rows[0]
    d_id, bus_name, created, updated, defaults, files, status = row[0], row[1], row[2], row[3], row[4], row[5], row[6]
    created_by = row[7] if len(row) > 7 else "namankshetri2@gmail.com"
    pos_company_id = row[8] if len(row) > 8 else None
    
    # Get items
    item_rows = execute_query("""
        SELECT id, source, category_name, product_name, variant_group_name, variations, 
               description, dietary_tag, master_status, menu_status, stock_status, 
               item_code, station, preparation_time, image_url_1, image_url_2, image_url_3, 
               tax_category, tax_type, tax_value, review_status, approved
        FROM draft_items WHERE draft_id = ?
    """, (draft_id,), conn=conn)
    
    items = []
    for r in item_rows:
        items.append({
            "id": r[0],
            "source": json.loads(r[1] or "{}"),
            "categoryName": r[2],
            "productName": r[3],
            "variantGroupName": r[4],
            "variations": json.loads(r[5] or "[]"),
            "description": r[6],
            "dietaryTag": r[7],
            "masterStatus": r[8],
            "menuStatus": r[9],
            "stockStatus": r[10],
            "itemCode": r[11],
            "station": r[12],
            "preparationTime": r[13],
            "imageUrl1": r[14],
            "imageUrl2": r[15],
            "imageUrl3": r[16],
            "taxCategory": r[17],
            "taxType": r[18],
            "taxValue": r[19],
            "reviewStatus": r[20],
            "approved": bool(r[21])
        })
        
    return {
        "id": d_id,
        "businessName": bus_name,
        "createdAt": created,
        "updatedAt": updated,
        "defaults": json.loads(defaults or "{}"),
        "files": json.loads(files or "[]"),
        "status": status,
        "createdBy": created_by,
        "posCompanyId": pos_company_id,
        "items": items
    }

def get_all_drafts(user_email: str = None, user_role: str = None) -> List[Dict[str, Any]]:
    """Return drafts filtered by ownership. Super admins see all; operators see only their own."""
    if user_role == "super_admin" or not user_email:
        rows = execute_query("SELECT id, business_name, created_at, updated_at, status, created_by, files FROM drafts ORDER BY updated_at DESC")
    else:
        rows = execute_query("SELECT id, business_name, created_at, updated_at, status, created_by, files FROM drafts WHERE LOWER(created_by) = LOWER(?) ORDER BY updated_at DESC", (user_email,))
    
    results = []
    for r in rows:
        results.append({
            "id": r[0],
            "businessName": r[1],
            "createdAt": r[2],
            "updatedAt": r[3],
            "status": r[4],
            "createdBy": r[5] if len(r) > 5 else None,
            "files": json.loads(r[6] or "[]") if len(r) > 6 else []
        })
    return results

def delete_draft(draft_id: str):
    execute_query("DELETE FROM drafts WHERE id = ?", (draft_id,), commit=True)
    execute_query("DELETE FROM draft_items WHERE draft_id = ?", (draft_id,), commit=True)
    execute_query("DELETE FROM audit_logs WHERE draft_id = ?", (draft_id,), commit=True)

def get_audit_logs(draft_id: str) -> List[Dict[str, Any]]:
    rows = execute_query('SELECT timestamp, action, details, "user" FROM audit_logs WHERE draft_id = ? ORDER BY timestamp DESC', (draft_id,))
    return [{
        "timestamp": r[0],
        "action": r[1],
        "details": r[2],
        "user": r[3]
    } for r in rows]

def save_learned_correction(entry_type: str, original_val: str, corrected_val: str):
    if not original_val or not corrected_val:
        return
    original_val = original_val.strip()
    corrected_val = corrected_val.strip()
    if original_val == corrected_val or original_val.lower() == corrected_val.lower():
        return
        
    try:
        execute_query("""
            INSERT INTO learning_memory (entry_type, original_val, corrected_val, frequency)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(entry_type, original_val) DO UPDATE SET
                corrected_val = EXCLUDED.corrected_val,
                frequency = learning_memory.frequency + 1
        """, (entry_type, original_val, corrected_val), commit=True)
    except Exception as e:
        print(f"Error saving learning memory item: {e}")

def get_learned_corrections(entry_type: str) -> Dict[str, str]:
    corrections = {}
    try:
        rows = execute_query("SELECT original_val, corrected_val FROM learning_memory WHERE entry_type = ?", (entry_type,))
        for orig, corr in rows:
            corrections[orig.lower().strip()] = corr
    except Exception as e:
        print(f"Error reading learning memory: {e}")
    return corrections


def hash_password(password: str) -> str:
    import hashlib
    import os
    salt = os.urandom(16).hex()
    pwd_bytes = password.encode('utf-8')
    salt_bytes = salt.encode('utf-8')
    h = hashlib.pbkdf2_hmac('sha256', pwd_bytes, salt_bytes, 100000)
    return f"{salt}:{h.hex()}"


def verify_password(password: str, hashed_str: str) -> bool:
    try:
        if not hashed_str or ":" not in hashed_str:
            return False
        import hashlib
        salt, expected_hash_hex = hashed_str.split(":", 1)
        pwd_bytes = password.encode('utf-8')
        salt_bytes = salt.encode('utf-8')
        h = hashlib.pbkdf2_hmac('sha256', pwd_bytes, salt_bytes, 100000)
        return h.hex() == expected_hash_hex
    except Exception:
        return False


def get_user_by_email(email: str) -> Optional[Dict[str, Any]]:
    rows = execute_query("SELECT id, email, role, password_hash, is_allowed, created_at FROM users WHERE LOWER(email) = LOWER(?)", (email.strip(),))
    if rows:
        r = rows[0]
        return {
            "id": r[0],
            "email": r[1],
            "role": r[2],
            "password_hash": r[3],
            "is_allowed": bool(r[4]),
            "created_at": r[5]
        }
    return None


def create_user(email: str, role: str, raw_password: Optional[str] = None):
    pwd_hash = hash_password(raw_password) if raw_password else None
    execute_query("""
        INSERT INTO users (email, role, password_hash, is_allowed, created_at)
        VALUES (?, ?, ?, 1, ?)
    """, (email.strip(), role.strip(), pwd_hash, datetime.datetime.utcnow().isoformat()), commit=True)


def get_all_users() -> List[Dict[str, Any]]:
    rows = execute_query("SELECT id, email, role, is_allowed, created_at FROM users ORDER BY created_at DESC")
    return [{
        "id": r[0],
        "email": r[1],
        "role": r[2],
        "is_allowed": bool(r[3]),
        "created_at": r[4]
    } for r in rows]


def delete_user(email: str):
    super_admin_email = os.getenv("SUPER_ADMIN_EMAIL", "admin@menuninja.local").strip().lower()
    execute_query("DELETE FROM users WHERE LOWER(email) = LOWER(?) AND LOWER(email) != ?", (email.strip().lower(), super_admin_email), commit=True)


def update_user_allowed(email: str, is_allowed: bool):
    execute_query("UPDATE users SET is_allowed = ? WHERE LOWER(email) = LOWER(?)", (int(is_allowed), email.strip()), commit=True)


def create_pos_company(company_name: str, output_format: str, webhook_url: Optional[str] = None, api_key: Optional[str] = None, conn = None) -> Dict[str, Any]:
    company_id = uuid.uuid4().hex[:12]
    if not api_key:
        api_key = f"pos-{uuid.uuid4().hex[:16]}"
    now = datetime.datetime.utcnow().isoformat()
    execute_query("""
        INSERT INTO pos_companies (id, company_name, api_key, output_format, webhook_url, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (company_id, company_name.strip(), api_key.strip(), output_format.strip().lower(), webhook_url.strip() if webhook_url else None, now),
        commit=True,
        conn=conn
    )
    return {
        "id": company_id,
        "company_name": company_name,
        "api_key": api_key,
        "output_format": output_format,
        "webhook_url": webhook_url,
        "created_at": now
    }

def get_pos_company_by_api_key(api_key: str, conn = None) -> Optional[Dict[str, Any]]:
    rows = execute_query("SELECT id, company_name, api_key, output_format, webhook_url, created_at FROM pos_companies WHERE api_key = ?", (api_key.strip(),), conn=conn)
    if rows:
        r = rows[0]
        return {
            "id": r[0],
            "company_name": r[1],
            "api_key": r[2],
            "output_format": r[3],
            "webhook_url": r[4],
            "created_at": r[5]
        }
    return None

def get_all_pos_companies(conn = None) -> List[Dict[str, Any]]:
    rows = execute_query("SELECT id, company_name, api_key, output_format, webhook_url, created_at FROM pos_companies ORDER BY created_at DESC", conn=conn)
    return [{
        "id": r[0],
        "company_name": r[1],
        "api_key": r[2],
        "output_format": r[3],
        "webhook_url": r[4],
        "created_at": r[5]
    } for r in rows]

def delete_pos_company(company_id: str, conn = None):
    execute_query("DELETE FROM pos_companies WHERE id = ?", (company_id.strip(),), commit=True, conn=conn)

def update_pos_company(company_id: str, updates: Dict[str, Any], conn = None):
    fields = []
    params = []
    for k, v in updates.items():
        if k in ["company_name", "output_format", "webhook_url", "api_key"]:
            fields.append(f"{k} = ?")
            params.append(v)
    if fields:
        params.append(company_id)
        query = f"UPDATE pos_companies SET {', '.join(fields)} WHERE id = ?"
        execute_query(query, tuple(params), commit=True, conn=conn)


