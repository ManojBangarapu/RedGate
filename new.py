import os
import sqlite3
import certifi
import warnings
import logging
import traceback
import pandas as pd
from urllib.parse import quote_plus
from flask import Flask, render_template, request, jsonify
from flask_cors import CORS
from sqlalchemy import create_engine, inspect, text
from urllib3.exceptions import InsecureRequestWarning
from dotenv import load_dotenv
import re

# ─── CONFIG & LOGGING ─────────────────────────────────────────────────────────
logger = logging.getLogger(__name__)
BASE_DIR = os.path.dirname(__file__)
CONFIG_DB = os.path.join(BASE_DIR, "sample.db")

# Fallback MSSQL server
DEFAULT_MSSQL_SERVER = r"DESKTOP-GSJB5GJ"

os.environ["SSL_CERT_FILE"] = certifi.where()
warnings.filterwarnings("ignore", category=InsecureRequestWarning)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Load env
load_dotenv("ATT92742.env")

def get_config_value(key: str) -> str | None:
    """Read configuration from env or sample.db"""
    val = os.getenv(key)
    if val is not None and val != "":
        return val

    if os.path.exists(CONFIG_DB):
        try:
            conn = sqlite3.connect(CONFIG_DB)
            cur = conn.cursor()
            cur.execute("SELECT value FROM config WHERE key = ?", (key,))
            row = cur.fetchone()
            conn.close()
            return row[0] if row else None
        except Exception as e:
            logger.debug(f"Failed to read {key} from sample.db: {e}")
            return None
    return None

def get_db_mode() -> str:
    return (get_config_value("DB_MODE") or "mssql").lower()

# ─── FLASK SETUP ───────────────────────────────────────────────────────────────
app = Flask(__name__, template_folder="templates", static_folder="static")
CORS(app)

# ─── DATABASE CONNECTION ───────────────────────────────────────────────────────
def build_mssql_conn_str(db_name: str | None = None) -> str:
    """Build SQLAlchemy connection string for MSSQL"""
    server = get_config_value("MSSQL_SERVER") or DEFAULT_MSSQL_SERVER
    default_db = db_name or (get_config_value("MSSQL_DB") or "master")
    user = get_config_value("MSSQL_USER") or None
    pwd = get_config_value("MSSQL_PASS") or None
    driver_name = get_config_value("MSSQL_DRIVER") or "ODBC Driver 17 for SQL Server"

    if user and pwd:
        odbc_str = f"DRIVER={{{driver_name}}};SERVER={server};DATABASE={default_db};UID={user};PWD={pwd};"
    else:
        odbc_str = f"DRIVER={{{driver_name}}};SERVER={server};DATABASE={default_db};Trusted_Connection=yes;"

    return "mssql+pyodbc:///?odbc_connect=" + quote_plus(odbc_str)

def connect_to_database(db_name: str):
    """Return engine to a specific database"""
    mode = get_db_mode()
    if mode == "mssql":
        conn_str = build_mssql_conn_str(db_name)
        engine = create_engine(conn_str, pool_timeout=30, pool_recycle=3600)
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception as e:
            logger.error(f"MSSQL connect to DB '{db_name}' failed: {e}")
            raise
        logger.info(f"Connected to MSSQL database: {db_name}")
        return engine

    if os.path.exists(CONFIG_DB):
        uri = f"sqlite:///{CONFIG_DB}"
        return create_engine(uri, connect_args={"check_same_thread": False})

    raise RuntimeError("SQLite DB not found and DB_MODE is not mssql.")

# ─── TABLE EXTRACTION FUNCTIONS ────────────────────────────────────────────────

def extract_tables_from_prompt(prompt: str) -> tuple:
    """
    Extract source and target tables from validation prompt
    Handles formats like: 
    - "For source table dbo.department and target table dbo.employee1"
    - "source table dbo.orders and target table dbo.order1"
    - "validate count for source table X and target table Y"
    """
    # Try pattern: "source table X and target table Y"
    source_match = re.search(
        r'source\s+table\s+([a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*)', 
        prompt, 
        re.IGNORECASE
    )
    target_match = re.search(
        r'target\s+table\s+([a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*)', 
        prompt, 
        re.IGNORECASE
    )
    
    source_table = source_match.group(1) if source_match else None
    target_table = target_match.group(1) if target_match else None
    
    logger.info(f"Extracted - Source: {source_table}, Target: {target_table}")
    
    return source_table, target_table

def extract_where_conditions(prompt: str) -> str:
    """
    Extract WHERE conditions from prompt
    Examples:
    - "where status = 'Active'" → "status = 'Active'"
    - "where created_date > '2024-01-01'" → "created_date > '2024-01-01'"
    """
    where_match = re.search(
        r'where\s+(.+?)(?:\s+and\s+target|\s+for\s+source|$)', 
        prompt, 
        re.IGNORECASE
    )
    
    if where_match:
        condition = where_match.group(1).strip()
        logger.info(f"Extracted WHERE condition: {condition}")
        return condition
    
    return None

# ─── SQL BUILDER ───────────────────────────────────────────────────────────────

def build_count_sql(
    database: str,
    table: str,
    where_condition: str = None,
    distinct_column: str = None
) -> str:
    """
    Build COUNT SQL query (supports COUNT(*) and COUNT(DISTINCT column))

    Args:
        database: Database name (e.g., "gen_ai")
        table: Table name with schema (e.g., "dbo.department")
        where_condition: Optional WHERE clause (e.g., "status = 'Active'")
        distinct_column: Optional column for DISTINCT count (e.g., "department")

    Returns:
        SQL query string
    """

    if distinct_column:
        sql = f"""
            SELECT COUNT(DISTINCT {distinct_column}) AS row_count
            FROM {database}.{table}
        """
    else:
        sql = f"""
            SELECT COUNT(*) AS row_count
            FROM {database}.{table}
        """

    if where_condition:
        sql += f" WHERE {where_condition}"

    sql = sql.strip()
    logger.info(f"Built SQL: {sql}")
    return sql


def execute_count_query(engine, sql: str) -> int:
    """
    Execute SQL and return count result
    
    Args:
        engine: SQLAlchemy engine
        sql: SQL query string
    
    Returns:
        Count as integer
    """
    try:
        with engine.connect() as conn:
            result = conn.execute(text(sql))
            row = result.fetchone()
            count = int(row[0]) if row and row[0] is not None else 0
            logger.info(f"Query result: {count}")
            return count
    except Exception as e:
        logger.error(f"SQL execution failed: {e}\nSQL: {sql}")
        raise

# ─── ROUTES ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    try:
        return render_template("index.html")
    except Exception:
        return "Row Count Validation API is running."

@app.route("/api/databases", methods=["GET"])
def get_databases():
    """Get list of databases"""
    try:
        mode = get_db_mode()
        if mode == "mssql":
            engine = connect_to_database("master")
            query = "SELECT name FROM sys.databases WHERE database_id > 4 AND state = 0"
            with engine.connect() as conn:
                df = pd.read_sql(query, conn)
            return jsonify(df['name'].tolist())
        else:
            return jsonify([os.path.basename(CONFIG_DB)])
    except Exception as e:
        logger.error(f"Error fetching databases: {e}")
        return jsonify({"error": str(e)}), 500

@app.route("/api/tables", methods=["POST"])
def get_tables():
    """Get list of tables in a database"""
    try:
        data = request.get_json()
        db = data.get("database")
        if not db:
            return jsonify({"error": "Database name required"}), 400
        
        mode = get_db_mode()
        if mode == "mssql":
            engine = connect_to_database(db)
            inspector = inspect(engine)
            
            tables = []
            for schema in inspector.get_schema_names():
                for table in inspector.get_table_names(schema=schema):
                    tables.append(f"{schema}.{table}")
            
            return jsonify(tables)
        else:
            if not os.path.exists(CONFIG_DB):
                return jsonify({"error": "SQLite DB not available"}), 500
            engine = connect_to_database(db)
            query = """
              SELECT name
                FROM sqlite_master
               WHERE type = 'table'
                 AND name NOT LIKE 'sqlite_%'
               ORDER BY name
            """
            df = pd.read_sql(query, engine)
            return jsonify(df["name"].tolist())
            
    except Exception as e:
        logger.error(f"Error fetching tables: {e}")
        return jsonify({"error": str(e)}), 500

@app.route("/api/validate", methods=["POST"])
def validate():
    """
    Row count validation endpoint
    
    Request body:
    {
        "source_db": "gen_ai",
        "target_db": "general_ai", 
        "prompt": "For source table dbo.department and target table dbo.employee1 validate count"
    }
    
    Response:
    {
        "result": {
            "source_table": "dbo.department",
            "target_table": "dbo.employee1",
            "source_count": 10,
            "target_count": 15,
            "match": false,
            "status": "FAIL",
            "difference": 5,
            "source_sql": "SELECT COUNT(*) FROM gen_ai.dbo.department",
            "target_sql": "SELECT COUNT(*) FROM general_ai.dbo.employee1"
        }
    }
    """
    try:
        data = request.get_json()
        
        # Support both formats: source_db/sourcedb
        source_db = data.get("source_db") or data.get("sourcedb")
        target_db = data.get("target_db") or data.get("targetdb")
        prompt = data.get("prompt")
        
        logger.info(f"=== Validation Request ===")
        logger.info(f"Source DB: {source_db}")
        logger.info(f"Target DB: {target_db}")
        logger.info(f"Prompt: {prompt}")
        
        # Validate inputs
        if not all([source_db, target_db, prompt]):
            return jsonify({
                "error": "Missing required fields",
                "required": ["source_db", "target_db", "prompt"],
                "received": {"source_db": source_db, "target_db": target_db, "prompt": prompt}
            }), 400

        # Extract source and target tables from prompt
        source_table, target_table = extract_tables_from_prompt(prompt)
        
        if not source_table or not target_table:
            return jsonify({
                "error": "Could not extract source and target tables from prompt",
                "prompt": prompt,
                "hint": "Use format: 'For source table dbo.table1 and target table dbo.table2 validate count'"
            }), 400
        
        # Extract WHERE conditions (optional)
        where_condition = extract_where_conditions(prompt)
        
        # Connect to databases
        try:
            src_engine = connect_to_database(source_db)
            tgt_engine = connect_to_database(target_db)
        except Exception as e:
            return jsonify({
                "error": f"Database connection failed: {str(e)}",
                "source_db": source_db,
                "target_db": target_db
            }), 500
        
        # Build SQL queries
        src_sql = build_count_sql(source_db, source_table, where_condition)
        tgt_sql = build_count_sql(target_db, target_table, where_condition)
        
        # Execute queries
        try:
            src_count = execute_count_query(src_engine, src_sql)
            tgt_count = execute_count_query(tgt_engine, tgt_sql)
        except Exception as e:
            return jsonify({
                "error": f"Query execution failed: {str(e)}",
                "source_sql": src_sql,
                "target_sql": tgt_sql,
                "traceback": traceback.format_exc()
            }), 500
        
        # Prepare result
        match = src_count == tgt_count
        difference = abs(src_count - tgt_count)
        
        result = {
            "source_table": source_table,
            "target_table": target_table,
            "source_count": src_count,
            "target_count": tgt_count,
            "match": match,
            "status": "PASS" if match else "FAIL",
            "difference": difference,
            "source_sql": src_sql,
            "target_sql": tgt_sql,
            "where_condition": where_condition
        }
        
        logger.info(f"=== Validation Result ===")
        logger.info(f"Source Count: {src_count}")
        logger.info(f"Target Count: {tgt_count}")
        logger.info(f"Status: {result['status']}")
        
        return jsonify({"result": result})
        
    except Exception as e:
        logger.error(f"Validation error: {traceback.format_exc()}")
        return jsonify({
            "error": str(e),
            "traceback": traceback.format_exc(),
            "type": type(e).__name__
        }), 500

@app.route("/api/validate/batch", methods=["POST"])
def validate_batch():
    """
    Batch validation endpoint - handles multiple validation rules
    
    Request body:
    {
        "source_db": "gen_ai",
        "target_db": "general_ai",
        "rules": [
            "For source table dbo.department and target table dbo.department1 validate count",
            "For source table dbo.employees and target table dbo.employee1 validate count",
            "For source table dbo.orders and target table dbo.order1 validate count where status = 'Active'"
        ]
    }
    """
    try:
        data = request.get_json()
        source_db = data.get("source_db") or data.get("sourcedb")
        target_db = data.get("target_db") or data.get("targetdb")
        rules = data.get("rules", [])
        
        if not all([source_db, target_db, rules]):
            return jsonify({"error": "source_db, target_db, and rules are required"}), 400
        
        logger.info(f"=== Batch Validation Request ===")
        logger.info(f"Source DB: {source_db}")
        logger.info(f"Target DB: {target_db}")
        logger.info(f"Number of rules: {len(rules)}")
        
        results = []
        
        for idx, rule_prompt in enumerate(rules, start=1):
            logger.info(f"Processing rule {idx}/{len(rules)}: {rule_prompt}")
            
            try:
                # Create request for single validation
                single_request = {
                    "source_db": source_db,
                    "target_db": target_db,
                    "prompt": rule_prompt
                }
                
                # Extract tables
                source_table, target_table = extract_tables_from_prompt(rule_prompt)
                
                if not source_table or not target_table:
                    results.append({
                        "rule_index": idx,
                        "rule": rule_prompt,
                        "error": "Could not extract tables from prompt"
                    })
                    continue
                
                # Extract conditions
                where_condition = extract_where_conditions(rule_prompt)
                
                # Connect to databases
                src_engine = connect_to_database(source_db)
                tgt_engine = connect_to_database(target_db)
                
                # Build and execute queries
                src_sql = build_count_sql(source_db, source_table, where_condition)
                tgt_sql = build_count_sql(target_db, target_table, where_condition)
                
                src_count = execute_count_query(src_engine, src_sql)
                tgt_count = execute_count_query(tgt_engine, tgt_sql)
                
                # Prepare result
                match = src_count == tgt_count
                
                results.append({
                    "rule_index": idx,
                    "rule": rule_prompt,
                    "source_table": source_table,
                    "target_table": target_table,
                    "source_count": src_count,
                    "target_count": tgt_count,
                    "match": match,
                    "status": "PASS" if match else "FAIL",
                    "difference": abs(src_count - tgt_count),
                    "source_sql": src_sql,
                    "target_sql": tgt_sql
                })
                
            except Exception as e:
                logger.error(f"Error processing rule {idx}: {e}")
                results.append({
                    "rule_index": idx,
                    "rule": rule_prompt,
                    "error": str(e)
                })
        
        # Summary
        total = len(results)
        passed = sum(1 for r in results if r.get("status") == "PASS")
        failed = sum(1 for r in results if r.get("status") == "FAIL")
        errors = sum(1 for r in results if "error" in r)
        
        return jsonify({
            "summary": {
                "total": total,
                "passed": passed,
                "failed": failed,
                "errors": errors
            },
            "results": results
        })
        
    except Exception as e:
        logger.error(f"Batch validation error: {e}")
        return jsonify({"error": str(e), "traceback": traceback.format_exc()}), 500

# ─── RUN ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
