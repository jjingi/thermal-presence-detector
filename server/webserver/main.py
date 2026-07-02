from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, HTTPException, Depends, Cookie, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, RedirectResponse
import uvicorn
import asyncio
import json
import os
import time
import uuid
import secrets
import hashlib
import base64
import bcrypt
import httpx
import mysql.connector
from urllib.parse import urlencode
from dotenv import load_dotenv
import paho.mqtt.client as mqtt
from contextlib import asynccontextmanager


load_dotenv()

MQTT_TOPIC = os.getenv("MQTT_TOPIC")
MQTT_BROKER = os.getenv("MQTT_BROKER", "broker.emqx.io")
current_frame = None

OIDC_CLIENT_ID = os.getenv("OIDC_CLIENT_ID", "")
OIDC_CLIENT_SECRET = os.getenv("OIDC_CLIENT_SECRET", "")
OIDC_REDIRECT_URI = os.getenv("OIDC_REDIRECT_URI", "https://tech-assignment-7-jjingi.onrender.com/callback")
OIDC_AUTHORIZE_URL = "https://phylax.ece140.site/authorize"
OIDC_TOKEN_URL = "https://phylax.ece140.site/token"
OIDC_USERINFO_URL = "https://phylax.ece140.site/userinfo"

# In-memory store for PKCE code verifiers keyed by state
pkce_store: dict[str, str] = {}


def get_db():
    conn = mysql.connector.connect(
        host=os.getenv("DB_HOST", "db"),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "lab10"),
        port=int(os.getenv("DB_PORT", "3306")),
    )
    try:
        yield conn
    finally:
        conn.close()

# check session token, if there's session token, return user id and username
def get_current_user(
    session_token: str | None = Cookie(None),
    conn=Depends(get_db),
):
    if not session_token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        "SELECT users.id, users.username FROM sessions "
        "JOIN users ON sessions.user_id = users.id "
        "WHERE sessions.session_token = %s",
        (session_token,),
    )
    user = cursor.fetchone()
    cursor.close()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    return user


async def broadcast_frames():
    global current_frame, current_data
    try:
        while True:
            if current_frame and connected_clients:
                pixels = current_frame
                data = current_data or {}
                msg = json.dumps({
                    "type": "reading",
                    "mac_address": data.get("mac_address", ""),
                    "thermistor": float(data.get("thermistor", 0)),
                    "prediction": data.get("prediction", ""),
                    "confidence": float(data.get("confidence", 0)),
                    "thermal": round(sum(pixels) / len(pixels), 2),
                    "pixels": pixels,
                })
                for ws in connected_clients[:]:
                    try:
                        await ws.send_text(msg)
                    except Exception:
                        if ws in connected_clients:
                            connected_clients.remove(ws)
                current_frame = None
            await asyncio.sleep(0.1)
    except asyncio.CancelledError:
        pass


def on_message(client, userdata, msg):
    global current_frame, current_data
    try:
        data = json.loads(msg.payload.decode())
        print(f"[MQTT] Received on topic {msg.topic}: {list(data.keys())}", flush=True)
        if "pixels" in data and len(data["pixels"]) == 64:
            current_frame = data["pixels"]
            current_data = data
            print(f"[MQTT] Frame set, connected clients: {len(connected_clients)}", flush=True)
    except Exception as e:
        print(f"[MQTT] Error: {e}", flush=True)

def on_connect(client, userdata, flags, reason_code, properties):
    print(f"[MQTT] Connected with reason code: {reason_code}", flush=True)
    topic = f"{MQTT_TOPIC}/thermal_data" if MQTT_TOPIC else "+/thermal_data"
    client.subscribe(topic)
    print(f"[MQTT] Subscribed to {topic}", flush=True)

mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
mqtt_client.on_message = on_message
mqtt_client.on_connect = on_connect

@asynccontextmanager
async def lifespan(app):
    init_sql_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "init.sql"))
    for _ in range(30):
        try:
            conn = mysql.connector.connect(
                host=os.getenv("DB_HOST", "db"),
                user=os.getenv("DB_USER", "root"),
                password=os.getenv("DB_PASSWORD", ""),
                database=os.getenv("DB_NAME", "guessgame"),
                port=int(os.getenv("DB_PORT", "3306"))
            )
            cursor = conn.cursor()
            with open(init_sql_path, "r", encoding="utf-8") as file:
                for statement in file.read().split(";"):
                    statement = statement.strip()
                    if statement:
                        cursor.execute(statement)
            conn.commit()
            cursor.close()
            conn.close()
            break
        except mysql.connector.Error:
            time.sleep(1)
    try:
        mqtt_client.connect(MQTT_BROKER, 1883, 60)
        mqtt_client.loop_start()
        print(f"[MQTT] Connecting to {MQTT_BROKER}, topic prefix: {MQTT_TOPIC}", flush=True)
    except Exception as e:
        print(f"[MQTT] Connection error: {e}", flush=True)
    asyncio.create_task(broadcast_frames())
    yield
    try:
        mqtt_client.loop_stop()
    except Exception:
        pass

app = FastAPI(title="ESP32 Prediction Viewer", lifespan=lifespan)
templates = Jinja2Templates(directory="explorer/templates")
app.mount("/static", StaticFiles(directory="explorer/static"), name="static")

connected_clients: list[WebSocket] = []
VALID_COMMANDS = {"get_one", "start_continuous", "stop"}


def normalize_pixels(pixels_value):
    if isinstance(pixels_value, str):
        parsed = json.loads(pixels_value)
    else:
        parsed = pixels_value

    if not isinstance(parsed, list) or len(parsed) != 64:
        raise ValueError("pixels must contain exactly 64 values")

    return [float(value) for value in parsed]


# Auth pages 

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode()).digest()
    ).rstrip(b"=").decode()
    pkce_store[state] = code_verifier
    params = urlencode({
        "response_type": "code",
        "client_id": OIDC_CLIENT_ID,
        "redirect_uri": OIDC_REDIRECT_URI,
        "scope": "openid profile email",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    })
    phylax_url = f"{OIDC_AUTHORIZE_URL}?{params}"
    return templates.TemplateResponse("login.html", {"request": request, "phylax_url": phylax_url})


@app.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    return templates.TemplateResponse("register.html", {"request": request})


# OAuth / Phylax endpoints   

@app.get("/auth/phylax")
def auth_phylax():
    state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode()).digest()
    ).rstrip(b"=").decode()

    pkce_store[state] = code_verifier

    params = urlencode({
        "response_type": "code",
        "client_id": OIDC_CLIENT_ID,
        "redirect_uri": OIDC_REDIRECT_URI,
        "scope": "openid profile email",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    })
    return RedirectResponse(f"{OIDC_AUTHORIZE_URL}?{params}")


@app.get("/callback")
def auth_callback(code: str, state: str, conn=Depends(get_db)):
    code_verifier = pkce_store.pop(state, None)
    if not code_verifier:
        raise HTTPException(status_code=400, detail="Invalid state parameter")

    # Exchange authorization code for tokens
    token_response = httpx.post(
        OIDC_TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": OIDC_REDIRECT_URI,
            "client_id": OIDC_CLIENT_ID,
            "client_secret": OIDC_CLIENT_SECRET,
            "code_verifier": code_verifier,
        },
    )
    if token_response.status_code != 200:
        raise HTTPException(status_code=401, detail="Token exchange failed")

    tokens = token_response.json()
    access_token = tokens["access_token"]

    # Fetch user info
    userinfo_response = httpx.get(
        OIDC_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    if userinfo_response.status_code != 200:
        raise HTTPException(status_code=401, detail="Failed to fetch user info")

    userinfo = userinfo_response.json()
    sub = userinfo["sub"]
    username = userinfo.get("name", sub)
    email = userinfo.get("email", "")

    # Upsert user: create if new, update if existing
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id FROM users WHERE sub = %s", (sub,))
    existing = cursor.fetchone()
    if existing:
        user_id = existing["id"]
        cursor.execute(
            "UPDATE users SET username = %s, email = %s WHERE id = %s",
            (username, email, user_id),
        )
    else:
        cursor.execute(
            "INSERT INTO users (sub, username, email) VALUES (%s, %s, %s)",
            (sub, username, email),
        )
        user_id = cursor.lastrowid

    # Create session
    session_token = str(uuid.uuid4())
    cursor.execute(
        "INSERT INTO sessions (user_id, session_token) VALUES (%s, %s)",
        (user_id, session_token),
    )
    conn.commit()
    cursor.close()

    response = RedirectResponse(url="/", status_code=302)
    response.set_cookie(key="session_token", value=session_token, httponly=True)
    return response


# Auth API endpoints 

# register new user
@app.post("/api/register")
async def api_register(payload: dict, response: Response, conn=Depends(get_db)):
    username = payload.get("username") if isinstance(payload, dict) else None
    password = payload.get("password") if isinstance(payload, dict) else None

    # check if username and password are provided
    if not username or not password:
        raise HTTPException(status_code=400, detail="username and password are required")

    # hash password
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    cursor = conn.cursor()
    # insert new user into database
    try:
        cursor.execute(
            "INSERT INTO users (username, password_hash) VALUES (%s, %s)",
            (username, hashed),
        )
        conn.commit()
    except mysql.connector.IntegrityError:
        cursor.close()
        raise HTTPException(status_code=409, detail="Username already exists")
    
    # generate session token
    user_id = cursor.lastrowid
    session_token = str(uuid.uuid4())
    # insert session token into database
    cursor.execute(
        "INSERT INTO sessions (user_id, session_token) VALUES (%s, %s)",
        (user_id, session_token),
    )
    conn.commit()
    cursor.close()
    response.set_cookie(key="session_token", value=session_token, httponly=True)
    return {"detail": "Registered successfully"}


@app.post("/api/login")
async def api_login(payload: dict, response: Response, conn=Depends(get_db)):
    username = payload.get("username") if isinstance(payload, dict) else None
    password = payload.get("password") if isinstance(payload, dict) else None

    # check if username and password are provided
    if not username or not password:
        raise HTTPException(status_code=400, detail="username and password are required")

    # check if username and password are correct
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM users WHERE username = %s", (username,))
    user = cursor.fetchone()
    cursor.close()
    if not user or not bcrypt.checkpw(password.encode(), user["password_hash"].encode()):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    # generate session token
    session_token = str(uuid.uuid4())
    # insert session token into database
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO sessions (user_id, session_token) VALUES (%s, %s)",
        (user["id"], session_token),
    )
    conn.commit()
    cursor.close()
    response.set_cookie(key="session_token", value=session_token, httponly=True)
    return {"detail": "Logged in successfully"}


@app.post("/api/logout")
async def api_logout(session_token: str | None = Cookie(None), conn=Depends(get_db)):
    if session_token:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM sessions WHERE session_token = %s", (session_token,))
        conn.commit()
        cursor.close()
    response = RedirectResponse(url="/login", status_code=302)
    response.delete_cookie("session_token")
    return response


# Dashboard (Protected page)

@app.get("/")
async def home(request: Request, session_token: str | None = Cookie(None)):
    if not session_token:
        return RedirectResponse(url="/login", status_code=302)
    # Only connect to DB when a cookie actually exists
    try:
        conn = mysql.connector.connect(
            host=os.getenv("DB_HOST", "db"),
            user=os.getenv("DB_USER", "root"),
            password=os.getenv("DB_PASSWORD", ""),
            database=os.getenv("DB_NAME", "lab10"),
            port=int(os.getenv("DB_PORT", "3306")),
        )
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT users.id FROM sessions "
            "JOIN users ON sessions.user_id = users.id "
            "WHERE sessions.session_token = %s",
            (session_token,),
        )
        user = cursor.fetchone()
        cursor.close()
        conn.close()
    except Exception:
        return RedirectResponse(url="/login", status_code=302)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse("index.html", {"request": request})


# WebSocket 

async def _accept_websocket(websocket: WebSocket):
    await websocket.accept()
    connected_clients.append(websocket)
    try:
        while True:
            await asyncio.sleep(5)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        if websocket in connected_clients:
            connected_clients.remove(websocket)


# Protected API endpoints 

@app.post("/api/command")
async def receive_command(payload: dict, current_user=Depends(get_current_user)):
    command = payload.get("command") if isinstance(payload, dict) else None
    if command not in VALID_COMMANDS:
        raise HTTPException(status_code=400, detail="Unknown command")
    return {"command": command}


@app.post("/api/readings")
async def create_reading(payload: dict, conn=Depends(get_db), current_user=Depends(get_current_user)):
    mac_address = payload.get("mac_address") if isinstance(payload, dict) else None
    pixels = payload.get("pixels") if isinstance(payload, dict) else None
    thermistor = payload.get("thermistor") if isinstance(payload, dict) else None
    prediction = payload.get("prediction") if isinstance(payload, dict) else None
    confidence = payload.get("confidence") if isinstance(payload, dict) else None

    if not mac_address or not isinstance(mac_address, str):
        raise HTTPException(status_code=400, detail="mac_address is required")
    if not isinstance(pixels, list) or len(pixels) != 64:
        raise HTTPException(status_code=400, detail="pixels must be an array of 64 values")
    if thermistor is None:
        raise HTTPException(status_code=400, detail="thermistor is required")
    if not prediction or not isinstance(prediction, str):
        raise HTTPException(status_code=400, detail="prediction is required")
    if confidence is None:
        raise HTTPException(status_code=400, detail="confidence is required")

    try:
        thermistor_value = float(thermistor)
        confidence_value = float(confidence)
        pixel_values = normalize_pixels(pixels)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="thermistor, confidence, and pixels must be numeric")

    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO devices (mac_address)
        VALUES (%s)
        ON DUPLICATE KEY UPDATE last_seen = CURRENT_TIMESTAMP
        """,
        (mac_address,),
    )
    cursor.execute(
        """
        INSERT INTO readings (mac_address, thermistor_temp, prediction, confidence, pixels)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (mac_address, thermistor_value, prediction, confidence_value, json.dumps(pixel_values)),
    )
    conn.commit()
    reading_id = cursor.lastrowid
    cursor.close()

    avg_temp = sum(pixel_values) / len(pixel_values)
    ws_message = json.dumps({
        "type": "reading",
        "thermistor": thermistor_value,
        "prediction": prediction,
        "confidence": confidence_value,
        "thermal": round(avg_temp, 2),
        "pixels": pixel_values,
    })
    for client in connected_clients[:]:
        try:
            await client.send_text(ws_message)
        except Exception:
            if client in connected_clients:
                connected_clients.remove(client)

    return {"id": int(reading_id)}


@app.get("/api/readings")
async def list_readings(device_mac: str | None = None, conn=Depends(get_db), current_user=Depends(get_current_user)):
    cursor = conn.cursor(dictionary=True)
    if device_mac:
        cursor.execute(
            """
            SELECT id, mac_address, thermistor_temp, prediction, confidence, pixels
            FROM readings WHERE mac_address = %s ORDER BY id ASC
            """,
            (device_mac,),
        )
    else:
        cursor.execute(
            """
            SELECT id, mac_address, thermistor_temp, prediction, confidence, pixels
            FROM readings ORDER BY id ASC
            """
        )
    rows = cursor.fetchall()
    cursor.close()
    response_rows = []
    for row in rows:
        try:
            parsed_pixels = normalize_pixels(row["pixels"])
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        response_rows.append({
            "id": int(row["id"]),
            "mac_address": row["mac_address"],
            "thermistor_temp": float(row["thermistor_temp"]),
            "prediction": row["prediction"],
            "confidence": float(row["confidence"]),
            "pixels": parsed_pixels,
        })
    return response_rows


@app.get("/api/devices")
async def list_devices(conn=Depends(get_db), current_user=Depends(get_current_user)):
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT d.mac_address, COUNT(r.id) AS reading_count, d.created_at AS first_seen
        FROM devices d
        LEFT JOIN readings r ON r.mac_address = d.mac_address
        GROUP BY d.mac_address, d.created_at
        ORDER BY d.mac_address ASC
        """
    )
    rows = cursor.fetchall()
    cursor.close()
    return [
        {
            "mac_address": row["mac_address"],
            "reading_count": int(row["reading_count"]),
            "first_seen": row["first_seen"],
        }
        for row in rows
    ]


@app.delete("/api/readings/{reading_id}")
async def delete_reading(reading_id: int, conn=Depends(get_db), current_user=Depends(get_current_user)):
    cursor = conn.cursor()
    cursor.execute("DELETE FROM readings WHERE id = %s", (reading_id,))
    conn.commit()
    deleted_count = cursor.rowcount
    cursor.close()
    if deleted_count == 0:
        raise HTTPException(status_code=404, detail="Reading not found")
    return {"ok": True, "id": reading_id}


@app.websocket("/ws")
async def websocket_root(websocket: WebSocket):
    await _accept_websocket(websocket)


@app.websocket("/ws/live")
async def websocket_live(websocket: WebSocket):
    await _accept_websocket(websocket)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
