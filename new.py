from http import HTTPStatus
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
from openai import OpenAI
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
 
def generate_query_using_genai(prompt: str) -> str:
    try:
        client = OpenAI(api_key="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")
       
        response = client.responses.create(
            model="gpt-5-nano",
            input=f"{prompt}"
        )

        message = response.output_text
        return message
        
    except Exception as e:
        raise e
 
def execute_count_query(engine, sql: str) -> int:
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
       
        # # Extract WHERE conditions (optional)
        # where_condition = extract_where_conditions(prompt)
       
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
 
        # src_sql = generate_query_using_genai(f"here is the question that I was requested to help with : {prompt}  \n please generate a query to generate count for the first table only for db {source_db}, do not generate any extra text, just give me the query please apply where conditions if provided otherwise leave it")
        # tgt_sql = generate_query_using_genai(f"here is the question that I was requested to help with : {prompt}  \n please generate a query to generate count for the second table only for db {target_db}, do not generate any extra text, just give me the query please apply where conditions if provided otherwise leave it")
        src_sql = generate_query_using_genai(f"here is the question that I was requested to help with : {prompt}  \n please generate a query to generate count for the first table only, do not generate any extra text, just give me the query please apply where conditions if provided otherwise leave it")
        tgt_sql = generate_query_using_genai(f"here is the question that I was requested to help with : {prompt}  \n please generate a query to generate count for the second table only, do not generate any extra text, just give me the query please apply where conditions if provided otherwise leave it")       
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
            }), f"500, {e}"
    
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
            "where_condition": None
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
 
if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
 