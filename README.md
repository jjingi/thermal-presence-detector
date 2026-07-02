# Thermal Presence Detector

Real-time occupancy detection using an AMG8833 thermal camera, a TensorFlow Lite model running on an ESP32, and a live web dashboard.

## Demo

[Live Demo](https://tech-assignment-7-jjingi.onrender.com/) &nbsp;|&nbsp; [Video](https://youtube.com/shorts/rcsbw_iNzZQ)

## Overview

The system detects whether a person is present in a room using a low-resolution (8×8) thermal camera and a neural network trained to classify thermal frames as `PRESENT` or `EMPTY`. All inference runs on the ESP32 itself — no cloud ML needed. Readings stream to a web dashboard in real time over MQTT and WebSocket.

```
AMG8833 Sensor
      │
   ESP32 ──(TFLite inference)──► MQTT Broker
                                      │
                               FastAPI Server
                                  │       │
                               MySQL    WebSocket
                                  │       │
                              REST API  Browser Dashboard
```

## Features

- **On-device ML** — TensorFlow Lite Micro model runs inference on the ESP32
- **Live heatmap** — 8×8 thermal pixel grid rendered as a canvas heatmap in the browser
- **WebSocket streaming** — frames push to the browser in real time
- **REST API** — store, query, and delete readings; filter by device MAC address
- **Device registry** — each ESP32 is tracked by MAC address
- **OIDC authentication** — login with an external identity provider (PKCE flow)
- **Dockerized** — single `docker compose up` starts the web server and MySQL database

## Stack

| Layer | Technology |
|-------|-----------|
| Firmware | C++ / Arduino (PlatformIO), TensorFlow Lite Micro |
| Sensor | Adafruit AMG8833 (I²C) |
| Transport | MQTT (`paho-mqtt`) |
| Backend | FastAPI (Python), MySQL |
| Frontend | HTML / CSS / Vanilla JS, Canvas API |
| Infrastructure | Docker Compose |

## Project Structure

```
├── esp32/              # PlatformIO firmware project
│   ├── src/main.cpp    # Sensor read, inference, MQTT publish
│   └── include/        # TFLite model weights + WiFi/MQTT helpers
└── server/
    ├── docker-compose.yml
    └── webserver/
        ├── main.py     # FastAPI app (REST + WebSocket + OIDC)
        ├── Dockerfile
        └── webserver/  # HTML templates + static assets
```

## Running Locally

**Requirements:** Docker, Docker Compose, and a flashed ESP32 on the same MQTT broker.

1. Copy `server/.env.example` to `server/.env` and fill in your values:

   ```env
   DB_PASSWORD=yourpassword
   DB_NAME=thermaldb
   MQTT_BROKER=broker.emqx.io
   MQTT_TOPIC=your/topic
   OIDC_CLIENT_ID=...
   OIDC_CLIENT_SECRET=...
   OIDC_REDIRECT_URI=http://localhost:8000/callback
   ```

2. Start the stack:

   ```bash
   cd server
   docker compose up --build
   ```

3. Open `http://localhost:8000` in your browser.

## ESP32 Setup

1. Copy `esp32/env.example` to `esp32/.env` and fill in WiFi + MQTT credentials.
2. Drop your trained `model_data.h` and `model_params.h` into `esp32/include/`.
3. Build and flash with PlatformIO:

   ```bash
   cd esp32
   pio run --target upload
   ```

## API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Web dashboard |
| `WS` | `/ws` | Live thermal frame stream |
| `POST` | `/api/command` | Send command to ESP32 (`get_one`, `start_continuous`, `stop`) |
| `POST` | `/api/readings` | Store a reading |
| `GET` | `/api/readings` | List readings (optional `?device_mac=`) |
| `DELETE` | `/api/readings/{id}` | Delete a reading |
| `GET` | `/api/devices` | List registered ESP32 devices |

### Reading payload

```json
{
  "mac_address": "AA:BB:CC:DD:EE:FF",
  "pixels": [64 floats],
  "thermistor": 24.5,
  "prediction": "PRESENT",
  "confidence": 0.8765
}
```
