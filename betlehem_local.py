#!/usr/bin/env python3
"""
Betlehem Local Automation Daemon (ESP32 + Dual T34 Plugs)
=========================================================
100% LOKÁLNY REŽIM BEZ INTERNETU (cez MAC adresy a ARP tabuľku).
Funguje na akejkoľvek WiFi alebo Hotspote z mobilu/tabletu.

Komponenty:
1. Svetelná zásuvka: T34-Smart Plug+ (v3.4)
2. Nabíjacia zásuvka mobilu: T34-Smart Plug+ 2 (v3.4)
3. Senzor pohybu: ESP32-C3-SuperMini cez UDP broadcast (port 5005)
4. Prehrávač hudby: Koledy na shuffle & loop bez opakovania v cykle
"""

import os
import sys
import time
import glob
import random
import socket
import json
import subprocess
import threading
import concurrent.futures
import shutil
import datetime
import tinytuya

# ==============================================================================
# HARDVÉROVÁ KONFIGURÁCIA (načítaná z config.py)
# ==============================================================================
try:
    from config import (
        PLUG_LIGHT_MAC,
        PLUG_LIGHT_ID,
        PLUG_LIGHT_KEY,
        PLUG_LIGHT_VERSION,
        PLUG_CHARGER_MAC,
        PLUG_CHARGER_ID,
        PLUG_CHARGER_KEY,
        PLUG_CHARGER_VERSION,
        PLUG_DAY_MAC,
        PLUG_DAY_ID,
        PLUG_DAY_KEY,
        PLUG_DAY_VERSION,
        ESP32_MAC,
        UDP_PORT,
    )
except ImportError:
    raise SystemExit(
        "❌ Chýba súbor config.py! Skopírujte config.example.py ako config.py a vyplňte svoje údaje."
    )

# ==============================================================================
# NASTAVENIA ZVUKU, ČASOV A BATÉRIE
# ==============================================================================
# Priečinok s koledami (viditeľný aj v Správcovi súborov / cez USB ako Music/Koledy)
KOLEDY_DIR = os.path.expanduser("~/storage/music/Koledy")

# Úrovne systémovej hlasitosti Androidu (0 až 15 krokov)
VOL_IDLE_STEP = 0       # 0/15 = 0% ticho, keď nikto nestojí pred Betlehemom
VOL_ACTIVE_STEP = 11    # 11/15 = ~73% (najbližšie k 70%) hlasitosti telefónu pri návštevníkovi

# Rýchlosť plynulého stišovania a pridávania (Fade-in / Fade-out)
FADE_IN_STEP_DELAY = 0.15   # 150 ms na krok -> plynulé pridávanie trvá ~2.0 sekundy
FADE_OUT_STEP_DELAY = 0.20  # 200 ms na krok -> plynulé stišovanie trvá ~2.6 sekundy

LEAVE_DELAY_SECONDS = 10  # Doba držania svetla po odchode

# Nočný kľudový režim (21:00 až 07:00)
QUIET_HOURS_START = 21
QUIET_HOURS_END = 7

# Logovanie do súboru (max 10 súborov)
LOG_DIR = os.path.expanduser("~/betlehem_logs")
MAX_LOG_FILES = 10

# Limity nabíjania batérie
BATT_CHARGE_START = 20  # zapnúť nabíjanie pri <= 20%
BATT_CHARGE_STOP = 80   # vypnúť nabíjanie pri >= 80%

# ==============================================================================
# GLOBÁLNY STAV
# ==============================================================================
plug_light_ip = None
plug_charger_ip = None
plug_day_ip = None

local_light_plug = None
local_charger_plug = None
local_day_plug = None

light_state = False
charger_state = False
day_plug_state = False
night_mode_active = False
current_battery_pct = None
current_song_name = "Žiadna"

log_file_handle = None
log_lock = threading.Lock()
current_dashboard_line = ""

current_vol_step = VOL_IDLE_STEP
target_vol_step = VOL_IDLE_STEP
running = True

# Stav z ESP32
esp32_motion = False
last_motion_time = 0
last_esp32_ip = None
last_esp32_seen = 0

# ==============================================================================
# 0. LOGOVANIE DO SÚBORU (MAX 10) A DYNAMICKÝ DASHBOARD
# ==============================================================================

def init_logging():
    """Inicializuje priečinok logov, vymaže najstaršie ak ich je >= 10 a otvorí nový súbor."""
    global log_file_handle
    os.makedirs(LOG_DIR, exist_ok=True)
    existing = sorted(glob.glob(os.path.join(LOG_DIR, "betlehem_*.log")))
    while len(existing) >= MAX_LOG_FILES:
        oldest = existing.pop(0)
        try:
            os.remove(oldest)
        except Exception:
            pass
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = os.path.join(LOG_DIR, f"betlehem_{ts}.log")
    log_file_handle = open(log_path, "a", encoding="utf-8")
    return log_path

def log_event(msg: str, allow_in_night: bool = False):
    """Vypíše udalosť s časom nad spodný dashboard a uloží ju do log súboru."""
    if night_mode_active and not allow_in_night:
        return
    now_dt = datetime.datetime.now()
    time_short = now_dt.strftime("%H:%M:%S")
    time_full = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    console_line = f"[{time_short}] {msg}"
    file_line = f"[{time_full}] {msg}\n"

    with log_lock:
        sys.stdout.write(f"\r\033[K{console_line}\n")
        if current_dashboard_line:
            sys.stdout.write(current_dashboard_line)
        sys.stdout.flush()
        if log_file_handle:
            try:
                log_file_handle.write(file_line)
                log_file_handle.flush()
            except Exception:
                pass

def update_dashboard(status_text: str):
    """Dynamicky prepíše iba spodný riadok terminálu bez zalomenia a vytvárania nového riadku."""
    global current_dashboard_line
    cols = shutil.get_terminal_size((60, 24)).columns
    # Rezerva pre široké znaky (diakritika/emoji) a zabránenie line-wrapu v Termuxe
    max_len = max(20, cols - 4)
    if len(status_text) > max_len:
        status_text = status_text[:max_len - 1] + "~"
    with log_lock:
        current_dashboard_line = status_text
        sys.stdout.write(f"\r\033[K{status_text}")
        sys.stdout.flush()

# ==============================================================================
# 1. DYNAMICKÝ RESOLVER MAC ADRIES NA IP
# ==============================================================================

def get_local_subnets():
    """Zistí skutočnú aktívnu IPv4 podsieť na telefóne."""
    subnets = set()
    try:
        res = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=1)
        for line in res.stdout.splitlines():
            if "inet " in line and "127.0.0.1" not in line:
                parts = line.strip().split()
                if "inet" in parts:
                    idx = parts.index("inet")
                    ip = parts[idx + 1]
                    subnets.add('.'.join(ip.split('.')[:3]))
    except Exception:
        pass

    if not subnets:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(('8.8.8.8', 80))
            ip = s.getsockname()[0]
            s.close()
            subnets.add('.'.join(ip.split('.')[:3]))
        except Exception:
            subnets.add("10.247.60")

    return list(subnets)

def ping_subnet(prefix):
    """Rýchly ping na celú podsieť pre naplnenie ARP tabuľky."""
    def _probe(ip):
        try:
            subprocess.run(['ping', '-c', '1', '-W', '0.2', ip], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
        list(ex.map(_probe, [f"{prefix}.{i}" for i in range(1, 255)]))

def get_arp_table():
    """Prečíta systémovú ARP tabuľku z /proc/net/arp a vráti {mac: ip}."""
    table = {}
    if os.path.exists("/proc/net/arp"):
        try:
            with open("/proc/net/arp", "r") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 4:
                        ip = parts[0]
                        flags = parts[2]
                        mac = parts[3].lower().replace(":", "").replace("-", "")
                        if flags != "0x0" and mac != "000000000000" and ip != "0.0.0.0" and parts[0] != "IP":
                            table[mac] = ip
        except Exception:
            pass
    return table

def resolve_device_ips():
    """Nájde aktuálne IP adresy všetkých T34 zásuviek podľa MAC adries."""
    global plug_light_ip, plug_charger_ip, plug_day_ip

    m_light = PLUG_LIGHT_MAC.lower().replace(":", "").replace("-", "")
    m_charger = PLUG_CHARGER_MAC.lower().replace(":", "").replace("-", "")
    m_day = PLUG_DAY_MAC.lower().replace(":", "").replace("-", "")

    arp = get_arp_table()
    needed = [m_light, m_charger, m_day]
    missing = [m for m in needed if m not in arp]

    if missing:
        log_event(f"🔍 [MAC-Resolver] Chýbajú {len(missing)} zariadenia v ARP, overujem sieť...")
        for sub in get_local_subnets():
            ping_subnet(sub)
        time.sleep(0.2)
        arp = get_arp_table()

    if m_light in arp and plug_light_ip != arp[m_light]:
        plug_light_ip = arp[m_light]
        log_event(f"✅ [Svetlo Zásuvka] MAC {PLUG_LIGHT_MAC} -> IP: {plug_light_ip}")

    if m_charger in arp and plug_charger_ip != arp[m_charger]:
        plug_charger_ip = arp[m_charger]
        log_event(f"✅ [Nabíjačka Zásuvka] MAC {PLUG_CHARGER_MAC} -> IP: {plug_charger_ip}")

    if m_day in arp and plug_day_ip != arp[m_day]:
        plug_day_ip = arp[m_day]
        log_event(f"✅ [Day Control Zásuvka] MAC {PLUG_DAY_MAC} -> IP: {plug_day_ip}")

    return plug_light_ip, plug_charger_ip, plug_day_ip

# ==============================================================================
# 2. OVLÁDANIE ZARIADENÍ (100% LOKÁLNE)
# ==============================================================================

def init_local_devices():
    """Inicializuje inštancie tinytuya s aktuálnymi IP adresami."""
    global local_light_plug, local_charger_plug, local_day_plug

    resolve_device_ips()

    if plug_light_ip:
        local_light_plug = tinytuya.OutletDevice(
            dev_id=PLUG_LIGHT_ID,
            address=plug_light_ip,
            local_key=PLUG_LIGHT_KEY,
            version=PLUG_LIGHT_VERSION
        )
        local_light_plug.set_socketPersistent(False)
        local_light_plug.set_socketTimeout(1.5)

    if plug_charger_ip:
        local_charger_plug = tinytuya.OutletDevice(
            dev_id=PLUG_CHARGER_ID,
            address=plug_charger_ip,
            local_key=PLUG_CHARGER_KEY,
            version=PLUG_CHARGER_VERSION
        )
        local_charger_plug.set_socketPersistent(False)
        local_charger_plug.set_socketTimeout(1.5)

    if plug_day_ip:
        local_day_plug = tinytuya.OutletDevice(
            dev_id=PLUG_DAY_ID,
            address=plug_day_ip,
            local_key=PLUG_DAY_KEY,
            version=PLUG_DAY_VERSION
        )
        local_day_plug.set_socketPersistent(False)
        local_day_plug.set_socketTimeout(1.5)

def set_light(turn_on: bool):
    """Zapne/vypne zásuvku svetla lokálne."""
    global local_light_plug, light_state

    if not local_light_plug:
        init_local_devices()

    if local_light_plug:
        try:
            res = local_light_plug.turn_on() if turn_on else local_light_plug.turn_off()
            if isinstance(res, dict) and ('Error' not in res or 'dps' in res or 'protocol' in res):
                light_state = turn_on
                log_event(f"💡 [Svetlo] {'ZAPNUTÉ' if turn_on else 'VYPNUTÉ'}")
                return True
            else:
                log_event(f"⚠️ [Svetlo] Zariadenie odpovedalo: {res}")
        except Exception as e:
            log_event(f"⚠️ [Svetlo] Chyba spojenia ({e})")

    return False

def set_charger(turn_on: bool):
    """Zapne/vypne zásuvku nabíjačky lokálne."""
    global local_charger_plug, charger_state

    if not local_charger_plug:
        init_local_devices()

    if local_charger_plug:
        try:
            res = local_charger_plug.turn_on() if turn_on else local_charger_plug.turn_off()
            if isinstance(res, dict) and ('Error' not in res or 'dps' in res or 'protocol' in res):
                charger_state = turn_on
                log_event(f"🔋 [Nabíjačka] {'ZAPNUTÁ (nabíja sa)' if turn_on else 'VYPNUTÁ (odpojená)'}", allow_in_night=True)
                return True
            else:
                log_event(f"⚠️ [Nabíjačka] Zariadenie odpovedalo: {res}")
        except Exception as e:
            log_event(f"⚠️ [Nabíjačka] Chyba spojenia ({e})")

    return False

def set_day_plug(turn_on: bool, allow_in_night: bool = False):
    """Zapne/vypne Day Control zásuvku (napájanie ESP32) lokálne."""
    global local_day_plug, day_plug_state

    if not local_day_plug:
        init_local_devices()

    if local_day_plug:
        try:
            res = local_day_plug.turn_on() if turn_on else local_day_plug.turn_off()
            if isinstance(res, dict) and ('Error' not in res or 'dps' in res or 'protocol' in res):
                day_plug_state = turn_on
                log_event(f"🕒 [Day Control] {'ZAPNUTÁ (07:00-21:00)' if turn_on else 'VYPNUTÁ (21:00-07:00)'}", allow_in_night=allow_in_night)
                return True
            else:
                log_event(f"⚠️ [Day Control] Zariadenie odpovedalo: {res}", allow_in_night=allow_in_night)
        except Exception as e:
            log_event(f"⚠️ [Day Control] Chyba spojenia ({e})", allow_in_night=allow_in_night)

    return False

def get_battery_level():
    """Zistí percento batérie telefónu cez Termux:API bez blokovania."""
    try:
        res = subprocess.run(["termux-battery-status"], capture_output=True, text=True, timeout=0.8)
        if res.stdout:
            data = json.loads(res.stdout)
            return data.get("percentage")
    except Exception:
        pass
    return None

def check_quiet_hours():
    """Vráti True, ak je čas nočného kľudu (21:00 - 07:00)."""
    current_hour = time.localtime().tm_hour
    if QUIET_HOURS_START > QUIET_HOURS_END:
        return current_hour >= QUIET_HOURS_START or current_hour < QUIET_HOURS_END
    else:
        return QUIET_HOURS_START <= current_hour < QUIET_HOURS_END

def apply_phone_volume_step(step: int):
    """Nastaví systémovú hlasitosť médií v Android (0 až 15) bez zamrznutia."""
    try:
        step = max(0, min(15, int(step)))
        subprocess.run(
            ["termux-volume", "music", str(step)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=0.6
        )
    except Exception:
        pass

def apply_phone_volume(vol_pct: int):
    """Prevod percent (0-100) na krok (0-15) a aplikovanie."""
    step = int(round((vol_pct / 100.0) * 15))
    apply_phone_volume_step(step)

def volume_fader_thread():
    """Asynchrónny thread pre plynulé postupné zvyšovanie a znižovanie hlasitosti (fade-in / fade-out)."""
    global current_vol_step, target_vol_step, running

    apply_phone_volume_step(current_vol_step)

    while running:
        if check_quiet_hours():
            target = 0
        else:
            target = target_vol_step

        if current_vol_step != target:
            if current_vol_step < target:
                current_vol_step += 1
                delay = FADE_IN_STEP_DELAY
            else:
                current_vol_step -= 1
                delay = FADE_OUT_STEP_DELAY

            apply_phone_volume_step(current_vol_step)
            time.sleep(delay)
        else:
            time.sleep(0.08)

# ==============================================================================
# 3. UDP PRIJÍMAČ Z ESP32-C3
# ==============================================================================

def udp_listener_thread():
    """Počúva na UDP správy z ESP32-C3 na porte 5005."""
    global esp32_motion, last_motion_time, last_esp32_ip, last_esp32_seen, running

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", UDP_PORT))
    sock.settimeout(1.0)

    log_event(f"📡 [UDP-Listener] Počúvam na porte {UDP_PORT} pre signály z ESP32...")

    last_ping = 0
    while running:
        now = time.time()
        # Každých 10s pošli broadcast PING na registráciu IP telefónu u ESP32
        if now - last_ping > 10:
            last_ping = now
            try:
                sock.sendto(b"PING", ("255.255.255.255", UDP_PORT))
            except Exception:
                pass

        try:
            data, addr = sock.recvfrom(1024)
            msg = data.decode("utf-8").strip()
            if msg == "PING":
                continue
            last_esp32_ip = addr[0]
            last_esp32_seen = time.time()

            if msg == "MOTION:ON":
                esp32_motion = True
                last_motion_time = time.time()
            elif msg == "MOTION:OFF":
                esp32_motion = False
        except socket.timeout:
            continue
        except Exception:
            pass

    sock.close()

# ==============================================================================
# 4. PREHRÁVAČ KOLIED (SHUFFLE & LOOP BEZ OPAKOVANIA)
# ==============================================================================

def find_songs(directory: str = None):
    """Nájde všetky MP3 súbory v priečinku vrátane podpriečinkov."""
    target_dir = directory or KOLEDY_DIR
    os.makedirs(target_dir, exist_ok=True)
    songs = []
    for root, _, files in os.walk(target_dir):
        for fname in files:
            if fname.lower().endswith(".mp3"):
                songs.append(os.path.join(root, fname))
    return sorted(songs)

def audio_player_thread():
    """Asynchrónny prehrávač kolied na shuffle a loope."""
    global running, current_song_name

    while running:
        if check_quiet_hours():
            current_song_name = "Pozastavené (Nočný kľud 21-7h)"
            time.sleep(5)
            continue

        songs = find_songs(KOLEDY_DIR)
        if not songs:
            current_song_name = "Žiadne MP3"
            time.sleep(5)
            continue

        playlist = songs.copy()
        random.shuffle(playlist)
        total_songs = len(playlist)

        print(f"\n🔀 [Audio] Pripravený nový cyklus playlistu ({total_songs} skladieb, bez opakovania).", flush=True)

        for idx, song in enumerate(playlist, start=1):
            if not running or check_quiet_hours():
                break

            current_song_name = os.path.basename(song)
            vol_pct = int(round((current_vol_step / 15.0) * 100))
            print(f"\n🎵 [Audio] ({idx}/{total_songs}) Začína hrať: '{current_song_name}' | Aktuálna hlasitosť: {vol_pct}%", flush=True)

            proc = subprocess.Popen(
                ["play", "-q", song],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )

            while proc.poll() is None and running:
                if check_quiet_hours():
                    proc.terminate()
                    break
                time.sleep(0.5)

            if proc.poll() is None:
                proc.terminate()

# ==============================================================================
# 5. HLAVNÁ RIADIACA SLUČKA
# ==============================================================================

def main():
    global target_vol_step, running, current_battery_pct, light_state, charger_state, day_plug_state, night_mode_active

    log_path = init_logging()
    active_pct = int(round((VOL_ACTIVE_STEP / 15.0) * 100))
    print("=" * 70, flush=True)
    print("🎄 BETLEHEM GUARDIAN (ESP32 + TRIPLE T34) - 100% LOKÁLNY REŽIM 🎄", flush=True)
    print(f"💡 Svetlo Zásuvka MAC:     {PLUG_LIGHT_MAC} (T34, v{PLUG_LIGHT_VERSION})")
    print(f"🔋 Nabíjačka Zásuvka MAC:  {PLUG_CHARGER_MAC} (T34, v{PLUG_CHARGER_VERSION})")
    print(f"🕒 Day Control MAC:        {PLUG_DAY_MAC} (T34, v{PLUG_DAY_VERSION})")
    print(f"📡 Senzor pohybu:          ESP32-C3 UDP Broadcast (port {UDP_PORT})")
    print(f"🌙 Nočný režim:            {QUIET_HOURS_START}:00 - {QUIET_HOURS_END}:00 (hudba, svetlo aj ESP32 vypnuté)")
    print(f"🔋 Cyklus batérie:         Zapnúť pri <={BATT_CHARGE_START}% | Vypnúť pri >={BATT_CHARGE_STOP}%")
    print(f"🔊 Hlasitosť (Fade In/Out): 0% (ticho) <---> {active_pct}% ({VOL_ACTIVE_STEP}/15 krokov)")
    print(f"🎵 Priečinok s koledami:   {KOLEDY_DIR}")
    print(f"📝 Log súbor:              {log_path} (uchováva sa max {MAX_LOG_FILES})")
    print("=" * 70, flush=True)

    init_local_devices()

    # Overenie aktuálneho stavu Day Control zásuvky a nastavenie podľa času pri štarte
    is_night_init = check_quiet_hours()
    if local_day_plug:
        try:
            st_day = local_day_plug.status()
            if isinstance(st_day, dict) and 'dps' in st_day and '1' in st_day['dps']:
                day_plug_state = bool(st_day['dps']['1'])
        except Exception:
            pass

    if is_night_init:
        if day_plug_state:
            set_day_plug(False, allow_in_night=True)
        night_mode_active = True
        log_event(f"🌙 Spustenie nočného režimu ({QUIET_HOURS_START}:00 - {QUIET_HOURS_END}:00)", allow_in_night=True)
    else:
        if not day_plug_state:
            set_day_plug(True)
        night_mode_active = False

    # Overenie aktuálneho stavu nabíjačky a nastavenie podľa batérie hneď pri štarte
    if local_charger_plug:
        try:
            st = local_charger_plug.status()
            if isinstance(st, dict) and 'dps' in st and '1' in st['dps']:
                charger_state = bool(st['dps']['1'])
                log_event(f"🔌 [Nabíjačka] Aktuálny stav zo zásuvky: {'ZAPNUTÉ' if charger_state else 'VYPNUTÉ'}", allow_in_night=True)
        except Exception:
            pass

    batt_init = get_battery_level()
    if batt_init is not None:
        current_battery_pct = batt_init
        if batt_init <= BATT_CHARGE_START and not charger_state:
            log_event(f"🔋 [Štart] Batéria má {batt_init}% (<= {BATT_CHARGE_START}%) -> ZAPÍNAM NABÍJAČKU!", allow_in_night=True)
            set_charger(True)
        elif batt_init >= BATT_CHARGE_STOP and charger_state:
            log_event(f"🔋 [Štart] Batéria má {batt_init}% (>= {BATT_CHARGE_STOP}%) -> VYPÍNAM NABÍJAČKU!", allow_in_night=True)
            set_charger(False)

    udp_thread = threading.Thread(target=udp_listener_thread, daemon=True)
    udp_thread.start()

    fader_thread = threading.Thread(target=volume_fader_thread, daemon=True)
    fader_thread.start()

    audio_thread = threading.Thread(target=audio_player_thread, daemon=True)
    audio_thread.start()

    currently_present = False
    last_battery_check = 0
    last_esp_online = None

    try:
        while True:
            is_night = check_quiet_hours()
            now = time.time()

            # --- A. KONTROLA BATÉRIE (každých 30 sekúnd) ---
            if now - last_battery_check > 30:
                last_battery_check = now
                batt = get_battery_level()
                if batt is not None:
                    current_battery_pct = batt
                    if batt <= BATT_CHARGE_START and not charger_state:
                        set_charger(True)
                    elif batt >= BATT_CHARGE_STOP and charger_state:
                        set_charger(False)

            # --- B. NOČNÝ REŽIM (21:00 - 07:00) ---
            if is_night:
                if not night_mode_active:
                    if light_state:
                        set_light(False)
                    target_vol_step = 0
                    currently_present = False
                    set_day_plug(False, allow_in_night=True)
                    log_event(f"🌙 Spustenie nočného režimu ({QUIET_HOURS_START}:00 - {QUIET_HOURS_END}:00)", allow_in_night=True)
                    night_mode_active = True

                b_txt = f"{current_battery_pct}%" if current_battery_pct is not None else "N/A"
                update_dashboard(
                    f"NOC {QUIET_HOURS_START}-{QUIET_HOURS_END}h | "
                    f"Day:{'ON' if day_plug_state else 'OFF'} | "
                    f"Nab:{'ON' if charger_state else 'OFF'} {b_txt}"
                )
                time.sleep(2.0)
                continue
            else:
                if night_mode_active:
                    night_mode_active = False
                    last_esp_online = None
                    set_day_plug(True)
                    log_event(f"☀️ Ukončenie nočného režimu -> Denný režim ({QUIET_HOURS_END}:00 - {QUIET_HOURS_START}:00)")

            # --- C. DENNÝ REŽIM: VYHODNOTENIE POHYBU Z ESP32 ---
            esp_online = (now - last_esp32_seen) < 15
            if last_esp_online is not None and esp_online != last_esp_online:
                if esp_online:
                    log_event(f"📡 [ESP32] Pripojené ({last_esp32_ip})")
                else:
                    log_event("⚠️ [ESP32] Odpojené / nedostupné")
            last_esp_online = esp_online

            if esp32_motion:
                if not currently_present:
                    log_event(f"👤 [POHYB] Detekovaný návštevník -> Svetlo ON, hudba Fade-in na {active_pct}%")
                    target_vol_step = VOL_ACTIVE_STEP
                    set_light(True)
                    currently_present = True
            else:
                if currently_present and (now - last_motion_time > LEAVE_DELAY_SECONDS):
                    log_event(f"🚶 [KĽUD] Žiaden pohyb >{LEAVE_DELAY_SECONDS}s -> Svetlo OFF, hudba Fade-out na 0%")
                    target_vol_step = VOL_IDLE_STEP
                    set_light(False)
                    currently_present = False

            # --- D. DYNAMICKÝ DASHBOARD DOLE (iba prepisuje spodný riadok) ---
            stav_txt = "POHYB" if currently_present else "KLUD"
            b_txt = f"{current_battery_pct}%" if current_battery_pct is not None else "N/A"
            vol_pct = int(round((current_vol_step / 15.0) * 100))
            esp_txt = "ON" if esp_online else "OFF"

            update_dashboard(
                f"{stav_txt} | ESP:{esp_txt} | Sv:{'ON' if light_state else 'OFF'} | "
                f"Day:{'ON' if day_plug_state else 'OFF'} | "
                f"Nab:{'ON' if charger_state else 'OFF'} {b_txt} | "
                f"Vol:{vol_pct}%"
            )

            time.sleep(0.3)

    except KeyboardInterrupt:
        log_event("🛑 [Ukončenie] Vypínam systém a zhasínam svetlo...", allow_in_night=True)
        running = False
        set_light(False)
        apply_phone_volume_step(0)
        if log_file_handle:
            log_file_handle.close()
        print("", flush=True)

if __name__ == '__main__':
    main()
