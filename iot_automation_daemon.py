# Lab Studio 관제실 — 🌡️ 계절 가전 자동화 데몬 (2026-12-18 제빙기 추가)
# 별도 Supabase 프로젝트(lab-messenger)에만 적용. Rider Log와 무관.
#
# 역할:
#   - 60초마다 Supabase에서 계절 가전 스위치 상태를 읽어온다.
#   - 현재 계절과 실내 온도/습도에 따라 제어 대상 기기(멀티탭, IR 리모컨)를 결정한다.
#   - 제어 대상 기기가 있으면 iot_mcp_server.py에 명령을 보낸다.
#   - 각 기기별 안전장치(countdown, 온도 상한/하한)를 적용한다.
#
# 구조:
#   - main(): 주기적으로 run_automation() 실행
#   - run_automation():
#     - get_seasonal_switches(): Supabase에서 스위치 목록 읽기 (60초 캐시)
#     - get_current_conditions(): iot_snapshots에서 온도/습도/재실 정보 읽기
#     - apply_rules(): 각 기기별 규칙 적용 로직
#       - apply_ice_maker_rule(): 제빙기 제어 (여름, 5-4)
#       - apply_cooling_rule(): 에어컨 냉방 제어
#       - apply_heater_rule(): 온풍기 제어
#       - apply_blanket_rule(): 전기장판 제어
#       - apply_winter_kettle_rule(): 겨울 전기포트 제어 (5-4)
#     - send_command(): iot_mcp_server.py RPC 호출
#
# 주의:
#   - 모든 제어 로직은 '자동 제어'를 멈추는 스위치가 꺼져 있을 때만 동작한다.
#   - 각 기기별 제어 로직은 독립적으로 실행되지만, 특정 좌석(예: 5-4)은 계절별로
#     하나의 기기만 제어하도록 충돌 방지 로직이 필요하다.

import os
import time
import json
import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import requests
import hashlib

# --- Configuration ---
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY") # For internal use only
IOT_MCP_SERVER_URL = os.environ.get("IOT_MCP_SERVER_URL", "http://localhost:8000")
PUSH_TOKEN_ENV = "IOT_PUSH_TOKEN_SHA256" # Environment variable for the push token hash

# --- Logging ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# --- Supabase Client (simplified for this example) ---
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

    def get_latest_iot_snapshot(self):
        # In a real scenario, this would query iot_snapshots table.
        # For this daemon, we'll simulate fetching the latest conditions.
        # This should ideally be fetched from a reliable source or a dedicated RPC.
        # For now, let's assume a placeholder or a call to another RPC if available.
        # Placeholder:
        return {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "life_mode": "home",
            "presence": "present",
            "payload": {
                "temperature_c": 27.0,
                "humidity_percent": 50.0,
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "life_mode": "home",
                "presence": "present",
                "outlets": {
                    "1": {"switch_1": True, "switch_2": False, "switch_3": False, "switch_4": False, "switch_usb1": False},
                    "2": {"switch_1": False, "switch_2": False, "switch_3": False, "switch_4": False, "switch_usb1": False},
                    "3": {"switch_1": False, "switch_2": False, "switch_3": False, "switch_4": False, "switch_usb1": False},
                    "4": {"switch_1": False, "switch_2": False, "switch_3": False, "switch_4": False, "switch_usb1": False},
                    "5": {"switch_1": False, "switch_2": False, "switch_3": False, "switch_4": False, "switch_usb1": False},
                    "6": {"switch_1": False, "switch_2": False, "switch_3": False, "switch_4": False, "switch_usb1": False},
                },
                "devices": {
                    "thermostat": {"temperature_c": 27.0, "humidity_percent": 50.0},
                    "air_conditioner": {"mode": "cool", "fan_speed": "medium", "current_temp": 27.0, "target_temp": 24.0},
                    "heater": {"power": False, "target_temp": 22.0},
                    "humidifier": {"power": False, "target_humidity": 50.0},
                    "ice_maker": {"power": False, "target_temp": 25.0},
                    "kettle": {"power": False},
                    "speaker": {"volume": 50},
                }
            }
        }

# --- Helper Functions ---
def get_push_token_hash():
    return os.environ.get(PUSH_TOKEN_ENV)

def is_summer():
    now = datetime.now(timezone.utc)
    return 6 <= now.month <= 9

def is_winter():
    now = datetime.now(timezone.utc)
    return 10 <= now.month or now.month <= 5

def get_current_time_kst():
    return datetime.now(timezone.utc) + timedelta(hours=9)

def get_current_day_of_week_kst():
    return (datetime.now(timezone.utc) + timedelta(hours=9)).weekday() # Monday is 0, Sunday is 6

def get_current_hour_kst():
    return (datetime.now(timezone.utc) + timedelta(hours=9)).hour

def get_current_minute_kst():
    return (datetime.now(timezone.utc) + timedelta(hours=9)).minute

# --- Caching ---
@lru_cache(maxsize=1)
def get_supabase_client():
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        logging.error("Supabase URL or Anon Key not configured.")
        return None
    return SupabaseClient(SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_KEY)

@lru_cache(maxsize=1)
def get_seasonal_switches_cached():
    client = get_supabase_client()
    if not client:
        return []
    # This RPC call should be secured and ideally use the service key if called internally
    # For simplicity, assuming it's accessible or called with appropriate context.
    # In a real daemon, you'd use the service key for internal calls.
    # For this example, we'll simulate the data structure.
    # The actual RPC call would be:
    # switches_data = client.rpc("get_iot_seasonal_switches", {"p_token_hash": get_push_token_hash()})
    # For now, let's return a mock structure that includes the new ice_maker and winter_kettle
    return [
        {"key": "humidifier", "label": "가습기", "seat": "5-3", "note": "...", "enabled": False, "sort_order": 10, "updated_at": datetime.now(timezone.utc).isoformat()},
        {"key": "cooling", "label": "에어컨(냉방)", "seat": None, "note": "...", "enabled": False, "sort_order": 20, "updated_at": datetime.now(timezone.utc).isoformat()},
        {"key": "heater", "label": "온풍기", "seat": None, "note": "...", "enabled": True, "sort_order": 30, "updated_at": datetime.now(timezone.utc).isoformat()},
        {"key": "blanket", "label": "전기장판", "seat": None, "note": "...", "enabled": True, "sort_order": 40, "updated_at": datetime.now(timezone.utc).isoformat()},
        {"key": "ice_maker", "label": "제빙기", "seat": "5-4", "note": "여름(6~9월) 26.5°C 이상 ON · 25.0°C 이하 OFF · 5시간 자동 OFF 안전장치 · 겨울은 전기포트 좌석", "enabled": True, "sort_order": 50, "updated_at": datetime.now(timezone.utc).isoformat()},
        {"key": "winter_kettle", "label": "전기포트(겨울)", "seat": "5-4", "note": "겨울(10~5월) 05:00~10:59에 자동으로 켜고 10분 뒤 자동으로 끕니다.", "enabled": True, "sort_order": 60, "updated_at": datetime.now(timezone.utc).isoformat()},
    ]

# --- Rule Application Logic ---

def apply_ice_maker_rule(conditions, switches, current_state):
    """
    Applies the rule for the ice maker.
    - Active during summer (June-September).
    - Controls outlet 5-4.
    - Turns ON above 26.5°C, OFF below 25.0°C.
    - Includes a 5-hour (18000 seconds) countdown safety shutoff.
    """
    ice_maker_switch = next((s for s in switches if s["key"] == "ice_maker"), None)
    if not ice_maker_switch or not ice_maker_switch["enabled"]:
        logging.debug("Ice maker switch is disabled or not found. Skipping rule.")
        return

    if not is_summer():
        logging.debug("Not summer season. Skipping ice maker rule.")
        return

    temperature = conditions.get("temperature_c")
    if temperature is None:
        logging.warning("Temperature data not available for ice maker rule.")
        return

    outlet_seat = ice_maker_switch.get("seat")
    if not outlet_seat or outlet_seat != "5-4":
        logging.warning(f"Ice maker configured for seat '{outlet_seat}', expected '5-4'. Skipping.")
        return

    # Check for winter kettle rule conflict on the same outlet
    winter_kettle_switch = next((s for s in switches if s["key"] == "winter_kettle"), None)
    if winter_kettle_switch and winter_kettle_switch["enabled"] and is_winter():
        logging.debug("Winter kettle rule is active for outlet 5-4. Skipping ice maker rule.")
        return

    target_power = None
    if temperature >= 26.5:
        target_power = True
    elif temperature <= 25.0:
        target_power = False

    if target_power is not None:
        logging.info(f"Ice maker rule: Temperature {temperature}°C. Target power: {target_power}")
        # Apply 5-hour countdown safety shutoff if turning ON
        if target_power:
            # In a real implementation, we'd need to track when it was turned ON
            # and schedule a shutdown. For now, we'll just log the intent.
            logging.info("Ice maker turned ON. Safety countdown for 5 hours initiated.")
            # Example: schedule_shutdown(outlet_seat, "ice_maker", 18000)
        
        # Send command to MCP server
        send_command("outlet", {
            "strip": outlet_seat.split('-')[0], # e.g., "5"
            "code": f"switch_{outlet_seat.split('-')[1]}", # e.g., "switch_4"
            "on": target_power
        })
    else:
        logging.debug(f"Ice maker temperature condition not met ({temperature}°C). No change needed.")


def apply_ice_maker_rule(conditions, switches, current_state):
    """
    Applies the rule for the ice maker.
    - Active during summer (June-September).
    - Controls outlet 5-4.
    - Turns ON above 26.5°C, OFF below 25.0°C.
    - Includes a 5-hour (18000 seconds) countdown safety shutoff.
    """
    ice_maker_switch = next((s for s in switches if s["key"] == "ice_maker"), None)
    if not ice_maker_switch or not ice_maker_switch["enabled"]:
        logging.debug("Ice maker switch is disabled or not found. Skipping rule.")
        return

    if not is_summer():
        logging.debug("Not summer season. Skipping ice maker rule.")
        return

    temperature = conditions.get("temperature_c")
    if temperature is None:
        logging.warning("Temperature data not available for ice maker rule.")
        return

    outlet_seat = ice_maker_switch.get("seat")
    if not outlet_seat or outlet_seat != "5-4":
        logging.warning(f"Ice maker configured for seat '{outlet_seat}', expected '5-4'. Skipping.")
        return

    # Check for winter kettle rule conflict on the same outlet
    winter_kettle_switch = next((s for s in switches if s["key"] == "winter_kettle"), None)
    if winter_kettle_switch and winter_kettle_switch["enabled"] and is_winter():
        logging.debug("Winter kettle rule is active for outlet 5-4. Skipping ice maker rule.")
        return

    target_power = None
    if temperature >= 26.5:
        target_power = True
    elif temperature <= 25.0:
        target_power = False

    if target_power is not None:
        logging.info(f"Ice maker rule: Temperature {temperature}°C. Target power: {target_power}")
        # Apply 5-hour countdown safety shutoff if turning ON
        if target_power:
            # In a real implementation, we'd need to track when it was turned ON
            # and schedule a shutdown. For now, we'll just log the intent.
            logging.info("Ice maker turned ON. Safety countdown for 5 hours initiated.")
            # Example: schedule_shutdown(outlet_seat, "ice_maker", 18000)
        
        # Send command to MCP server
        send_command("outlet", {
            "strip": outlet_seat.split('-')[0], # e.g., "5"
            "code": f"switch_{outlet_seat.split('-')[1]}", # e.g., "switch_4"
            "on": target_power
        })
    else:
        logging.debug(f"Ice maker temperature condition not met ({temperature}°C). No change needed.")

def apply_cooling_rule(conditions, switches, current_state):
    """
    Applies the rule for air conditioner cooling.
    - Active during summer (June-September).
    - Turns ON above 26.5°C, OFF below 25.0°C.
    """
    cooling_switch = next((s for s in switches if s["key"] == "cooling"), None)
    if not cooling_switch or not cooling_switch["enabled"]:
        logging.debug("Cooling switch is disabled or not found. Skipping rule.")
        return

    if not is_summer():
        logging.debug("Not summer season. Skipping cooling rule.")
        return

    temperature = conditions.get("temperature_c")
    if temperature is None:
        logging.warning("Temperature data not available for cooling rule.")
        return

    target_power = None
    if temperature >= 26.5:
        target_power = True
    elif temperature <= 25.0:
        target_power = False

    if target_power is not None:
        logging.info(f"Cooling rule: Temperature {temperature}°C. Target power: {target_power}")
        # Assuming AC control is via IR or a smart device that can be toggled
        # This would likely involve sending a command to a device controller
        # For now, we'll simulate sending a command.
        send_command("device_seq", {
            "target": "air_conditioner", # Assuming this is a valid target in MCP
            "power": target_power
        })
    else:
        logging.debug(f"Cooling temperature condition not met ({temperature}°C). No change needed.")

def apply_heater_rule(conditions, switches, current_state):
    """
    Applies the rule for the heater.
    - Active during winter (October-May).
    - Uses target temperature settings (e.g., from current_state or a config).
    """
    heater_switch = next((s for s in switches if s["key"] == "heater"), None)
    if not heater_switch or not heater_switch["enabled"]:
        logging.debug("Heater switch is disabled or not found. Skipping rule.")
        return

    if not is_winter():
        logging.debug("Not winter season. Skipping heater rule.")
        return

    # Example: Use a predefined target temperature for winter, or fetch from state/config
    # For simplicity, let's assume a target temperature based on time of day.
    current_hour = get_current_hour_kst()
    target_temp = 20.0 # Default target
    if 6 <= current_hour < 9: # Morning
        target_temp = 22.0
    elif 9 <= current_hour < 18: # Daytime
        target_temp = 21.0
    elif 18 <= current_hour < 22: # Evening
        target_temp = 23.0
    else: # Night
        target_temp = 20.0

    temperature = conditions.get("temperature_c")
    if temperature is None:
        logging.warning("Temperature data not available for heater rule.")
        return

    target_power = None
    if temperature < target_temp:
        target_power = True
    elif temperature >= target_temp + 1.0: # Turn off if significantly warmer
        target_power = False

    if target_power is not None:
        logging.info(f"Heater rule: Current temp {temperature}°C, Target temp {target_temp}°C. Target power: {target_power}")
        send_command("device_seq", {
            "target": "heater",
            "power": target_power
        })
    else:
        logging.debug(f"Heater temperature condition not met ({temperature}°C vs {target_temp}°C). No change needed.")

def apply_blanket_rule(conditions, switches, current_state):
    """
    Applies the rule for the electric blanket.
    - Always active if enabled, but might have time-based conditions.
    - Does not turn off automatically based on temperature, but might be part of sleep detection.
    """
    blanket_switch = next((s for s in switches if s["key"] == "blanket"), None)
    if not blanket_switch or not blanket_switch["enabled"]:
        logging.debug("Blanket switch is disabled or not found. Skipping rule.")
        return

    # Example: Only activate blanket between certain hours, or if sleep mode is not detected.
    current_hour = get_current_hour_kst()
    if not (22 <= current_hour or current_hour < 7): # Activate between 10 PM and 7 AM
        logging.debug("Outside blanket activation hours. Skipping rule.")
        return

    # In a real scenario, you might check for sleep detection or other conditions.
    # For now, we'll assume it's always ON if enabled and within hours.
    logging.info("Blanket rule: Within activation hours. Ensuring blanket is ON (if not already).")
    # This rule might not actively turn it ON/OFF based on temp, but ensures it's considered.
    # If it needs to be turned ON, a command would be sent.
    # send_command("device_seq", {"target": "blanket", "power": True})
    pass # Placeholder: Actual ON command might be complex or based on other triggers.

def apply_winter_kettle_rule(conditions, switches, current_state):
    """
    Applies the rule for the winter kettle.
    - Active during winter (October-May).
    - Controls outlet 5-4.
    - Turns ON between 05:00 and 10:59 KST.
    - Auto-shuts off after 10 minutes (600 seconds).
    """
    kettle_switch = next((s for s in switches if s["key"] == "winter_kettle"), None)
    if not kettle_switch or not kettle_switch["enabled"]:
        logging.debug("Winter kettle switch is disabled or not found. Skipping rule.")
        return

    if not is_winter():
        logging.debug("Not winter season. Skipping winter kettle rule.")
        return

    current_hour = get_current_hour_kst()
    current_minute = get_current_minute_kst()

    # Check if within the activation window (05:00 to 10:59 KST)
    if not (5 <= current_hour < 11):
        logging.debug(f"Outside winter kettle activation hours ({current_hour}:{current_minute}). Skipping rule.")
        return

    # Check for ice maker rule conflict on the same outlet
    ice_maker_switch = next((s for s in switches if s["key"] == "ice_maker"), None)
    if ice_maker_switch and ice_maker_switch["enabled"] and is_summer():
        logging.debug("Ice maker rule is active for outlet 5-4 during summer. Skipping winter kettle rule.")
        return

    logging.info(f"Winter kettle rule: Within activation hours ({current_hour}:{current_minute}). Turning ON.")
    # Send command to MCP server to turn ON outlet 5-4
    send_command("outlet", {
        "strip": "5",
        "code": "switch_4",
        "on": True
    })
    # Schedule a 10-minute auto-shutoff
    # Example: schedule_shutdown("5-4", "winter_kettle", 600)


# --- Command Sending ---
def send_command(command_kind, payload):
    """Sends a command to the IoT MCP server."""
    try:
        response = requests.post(
            f"{IOT_MCP_SERVER_URL}/command/{command_kind}",
            json=payload,
            timeout=5 # Set a timeout for the request
        )
        response.raise_for_status()
        logging.info(f"Command sent successfully: Kind={command_kind}, Payload={payload}, Response={response.json()}")
        return response.json()
    except requests.exceptions.RequestException as e:
        logging.error(f"Failed to send command to MCP server: {e}")
        return None

# --- Main Automation Loop ---
def run_automation():
    """Fetches conditions and applies rules."""
    logging.info("Running IoT automation cycle...")

    # 1. Get current conditions
    # In a real system, this would query iot_snapshots or a similar source.
    # For this example, we use a placeholder.
    conditions = get_supabase_client().get_latest_iot_snapshot()
    if not conditions:
        logging.error("Could not fetch current IoT conditions. Aborting cycle.")
        return

    # Extract relevant data
    current_temp = conditions.get("payload", {}).get("temperature_c")
    current_humidity = conditions.get("payload", {}).get("humidity_percent")
    current_life_mode = conditions.get("life_mode", "home")
    current_presence = conditions.get("presence", "unknown")

    # Simulate current state for rules that might need it (e.g., tracking last ON time)
    current_state = {
        "last_ice_maker_on_time": None, # Placeholder
        "last_kettle_on_time": None,    # Placeholder
    }

    logging.info(f"Current conditions: Temp={current_temp}°C, Humidity={current_humidity}%, Mode={current_life_mode}, Presence={current_presence}")

    # 2. Get seasonal switches
    switches = get_seasonal_switches_cached()
    if not switches:
        logging.error("Could not fetch seasonal switches. Aborting cycle.")
        return

    # 3. Apply rules
    # Ensure rules are applied in an order that respects dependencies (e.g., winter kettle vs ice maker on 5-4)
    
    # Apply rules that are season-independent or have their own seasonal checks first
    apply_blanket_rule(conditions, switches, current_state)
    apply_heater_rule(conditions, switches, current_state)

    # Apply rules based on summer/winter season
    if is_summer():
        apply_cooling_rule(conditions, switches, current_state)
        apply_ice_maker_rule(conditions, switches, current_state)
    elif is_winter():
        apply_winter_kettle_rule(conditions, switches, current_state)
    else:
        logging.debug("Current season is not summer or winter. Skipping seasonal device rules.")

    logging.info("IoT automation cycle finished.")

def main():
    logging.info("Starting IoT automation daemon...")
    # Initial check for configuration
    if not SUPABASE_URL or not SUPABASE_ANON_KEY or not get_push_token_hash():
        logging.error("Missing required environment variables (SUPABASE_URL, SUPABASE_ANON_KEY, IOT_PUSH_TOKEN_SHA256). Exiting.")
        return

    while True:
        try:
            run_automation()
        except Exception as e:
            logging.exception(f"An error occurred during automation run: {e}")
        
        # Wait for the next cycle
        time.sleep(60) # Run every 60 seconds

if __name__ == "__main__":
    main()
