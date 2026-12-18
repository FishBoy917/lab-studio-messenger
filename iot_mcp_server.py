# Lab Studio 관제실 — 🏠 IoT MCP 서버 (2026-12-18 제빙기 통합)
# 별도 Supabase 프로젝트(lab-messenger)에만 적용. Rider Log와 무관.
#
# 역할:
#   - 외부 시스템(automation daemon, web UI)으로부터 기기 제어 명령을 받는다.
#   - Tuya, SmartThings 등 실제 기기 제어 API와 통신한다.
#   - 명령 실행 결과를 Supabase에 기록하거나 반환한다.
#   - 특정 좌석/기기에 대한 하드 락(사용 불가)을 적용한다.
#
# 구조:
#   - FastAPI 서버 실행
#   - /command/{command_kind} 엔드포인트:
#     - POST 요청으로 명령 수신 (e.g., /command/outlet, /command/device_seq)
#     - 명령 종류에 따라 적절한 제어 로직 호출
#     - 제어 로직:
#       - check_hard_locks(): 특정 기기/좌석이 잠겨 있는지 확인
#       - control_outlet(): 멀티탭 구멍 제어 (Tuya API 연동)
#       - control_device_seq(): 순차 제어 (IR 리모컨, 스마트 플러그 등)
#         - apply_ice_maker_control(): 제빙기 제어 로직 (Tuya countdown 포함)
#         - apply_winter_kettle_control(): 겨울 전기포트 제어 로직 (countdown 포함)
#   - Supabase 클라이언트: 명령 상태 업데이트, 스냅샷 푸시 등
#
# 주의:
#   - 실제 Tuya/SmartThings API 연동은 복잡하므로, 여기서는 시뮬레이션으로 대체한다.
#   - 각 제어 로직은 독립적으로 구현하되, 5-4 좌석은 계절별로 제빙기/전기포트 중 하나만 제어하도록
#     상호 배타적인 로직이 필요하다.

import os
import time
import json
import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
import requests
import hashlib

# --- Configuration ---
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY") # For internal use only
PUSH_TOKEN_ENV = "IOT_PUSH_TOKEN_SHA256" # Environment variable for the push token hash

# --- Logging ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# --- Supabase Client (simplified) ---
class SupabaseClient:
    def __init__(self, url, anon_key, service_key=None):
        self.url = url
        self.anon_key = anon_key
        self.service_key = service_key
        self.headers = {
            "apikey": self.anon_key,
            "Authorization": f"Bearer {self.anon_key}",
            "Content-Type": "application/json",
        }
        if service_key:
            self.headers["X-Supabase-Service-Role"] = service_key

    def rpc(self, function_name, params=None):
        endpoint = f"{self.url}/rest/v1/rpc/{function_name}"
        try:
            response = requests.post(endpoint, headers=self.headers, json=params or {})
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            logging.error(f"Supabase RPC error calling {function_name}: {e}")
            return None

    def push_iot_snapshot(self, token_hash, payload):
        return self.rpc("push_iot_snapshot", {"p_token_hash": token_hash, "p_payload": payload})

    def complete_iot_command(self, token_hash, cmd_id, status, result_text=None):
        return self.rpc("complete_iot_command", {
            "p_token_hash": token_hash,
            "p_id": str(cmd_id),
            "p_status": status,
            "p_result": result_text
        })

# --- Caching ---
@lru_cache(maxsize=1)
def get_supabase_client():
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        logging.error("Supabase URL or Anon Key not configured.")
        return None
    return SupabaseClient(SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_KEY)

def get_push_token_hash():
    return os.environ.get(PUSH_TOKEN_ENV)

# --- Hard Lock Logic ---
def check_hard_locks(seat_code):
    """
    Checks if a given seat code is hard-locked (cannot be controlled).
    Returns a reason string if locked, otherwise None.
    seat_code format: "strip-switch_X" or "device_name"
    """
    locked_seats = {
        "5-switch_3": "접속불량으로 사용을 중지한 구멍입니다", # Example: 5th strip, 3rd switch
        "3-switch_4": "로봇청소기 충전 도크 — 끊기면 청소기가 충전되지 않습니다", # Example: 3rd strip, 4th switch
    }
    if seat_code in locked_seats:
        return locked_seats[seat_code]
    return None

# --- Device Control Functions (Simulated) ---

def simulate_tuya_outlet_control(strip, switch_code, on_state):
    """Simulates controlling a Tuya outlet."""
    seat_code = f"{strip}-{switch_code}"
    lock_reason = check_hard_locks(seat_code)
    if lock_reason:
        raise HTTPException(status_code=403, detail=f"Cannot control {seat_code}: {lock_reason}")
    
    logging.info(f"Simulating Tuya outlet control: Strip {strip}, Switch {switch_code}, Power: {on_state}")
    # In a real implementation, this would call the Tuya API.
    # For now, we just log and return success.
    return {"status": "success", "seat": seat_code, "power": on_state}

def simulate_device_control(target_device, power_state, **kwargs):
    """Simulates controlling other smart devices (e.g., AC, Heater, Ice Maker)."""
    lock_reason = check_hard_locks(f"device_{target_device}")
    if lock_reason:
        raise HTTPException(status_code=403, detail=f"Cannot control device '{target_device}': {lock_reason}")

    logging.info(f"Simulating device control: Target={target_device}, Power={power_state}, Params={kwargs}")
    
    # Specific logic for ice maker and winter kettle with countdowns
    if target_device == "ice_maker":
        if power_state:
            # Simulate starting a 5-hour countdown
            countdown_seconds = 18000
            logging.info(f"Ice maker turned ON. Initiating {countdown_seconds}s countdown.")
            # In a real system, this would schedule a shutdown command.
        else:
            logging.info("Ice maker turned OFF.")
        return {"status": "success", "device": target_device, "power": power_state, "countdown_initiated": power_state}
    
    elif target_device == "kettle": # Assuming 'kettle' target maps to winter_kettle
        if power_state:
            # Simulate starting a 10-minute countdown
            countdown_seconds = 600
            logging.info(f"Kettle turned ON. Initiating {countdown_seconds}s countdown.")
            # In a real system, this would schedule a shutdown command.
        else:
            logging.info("Kettle turned OFF.")
        return {"status": "success", "device": target_device, "power": power_state, "countdown_initiated": power_state}
    
    # Generic device control simulation
    return {"status": "success", "device": target_device, "power": power_state, **kwargs}

# --- FastAPI App ---
app = FastAPI()

# --- Command Endpoints ---

@app.post("/command/outlet")
async def handle_outlet_command(request: Request):
    try:
        data = await request.json()
        strip = data.get("strip")
        code = data.get("code")
        on_state = data.get("on")

        if strip is None or code is None or on_state is None:
            raise HTTPException(status_code=400, detail="Missing required parameters: strip, code, on")
        if not isinstance(on_state, bool):
            raise HTTPException(status_code=400, detail="'on' must be a boolean")

        result = simulate_tuya_outlet_control(strip, code, on_state)
        return JSONResponse(content=result)
    except HTTPException as e:
        raise e
    except Exception as e:
        logging.error(f"Error processing outlet command: {e}")
        raise HTTPException(status_code=500, detail="Internal server error controlling outlet")

@app.post("/command/device_seq")
async def handle_device_seq_command(request: Request):
    try:
        data = await request.json()
        target = data.get("target")
        power = data.get("power")
        
        if target is None or power is None:
            raise HTTPException(status_code=400, detail="Missing required parameters: target, power")
        if not isinstance(power, bool):
            raise HTTPException(status_code=400, detail="'power' must be a boolean")

        # Extract other potential parameters for device control
        params = {k: v for k, v in data.items() if k not in ["target", "power"]}

        result = simulate_device_control(target, power, **params)
        return JSONResponse(content=result)
    except HTTPException as e:
        raise e
    except Exception as e:
        logging.error(f"Error processing device_seq command: {e}")
        raise HTTPException(status_code=500, detail="Internal server error controlling device")

# --- Health Check ---
@app.get("/health")
async def health_check():
    return {"status": "ok"}

# --- Main Execution (for running the server) ---
if __name__ == "__main__":
    import uvicorn
    logging.info("Starting IoT MCP Server...")
    # Note: In a production environment, you would use a proper WSGI server like Gunicorn.
    # This is for development/testing purposes.
    uvicorn.run(app, host="0.0.0.0", port=8000)
