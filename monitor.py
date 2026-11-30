
import os
import json
import re
import time
import requests
from bs4 import BeautifulSoup

# =====================================
# CONFIGURATION
# =====================================

URL = "https://testcisia.it/calendario.php?tolc=cents&lingua=inglese"

TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()

STATE_FILE = "state.json"
TEST_TELEGRAM = os.getenv("TEST_TELEGRAM", "false").lower() == "true"

MAX_RETRIES = 5
CONNECT_TIMEOUT = 15
READ_TIMEOUT = 60

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9,it;q=0.8",
}


# =====================================
# TELEGRAM
# =====================================

def send_telegram(message):
    telegram_url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"

    response = requests.post(
        telegram_url,
        data={
            "chat_id": CHAT_ID,
            "text": message
        },
        timeout=(10, 20)
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(f"Telegram error: {result}")


# =====================================
# FETCH CISIA WITH RETRIES
# =====================================

def fetch_cisia_page():

    session = requests.Session()
    session.headers.update(HEADERS)

    for attempt in range(1, MAX_RETRIES + 1):

        try:
            print(
                f"Connecting to CISIA "
                f"(attempt {attempt}/{MAX_RETRIES})..."
            )

            response = session.get(
                URL,
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT)
            )

            response.raise_for_status()

            if not response.text.strip():
                raise RuntimeError("CISIA returned an empty response.")

            print("CISIA connection successful.")

            return response.text

        except requests.exceptions.RequestException as e:

            print(f"CISIA request failed: {e}")

            if attempt == MAX_RETRIES:
                raise RuntimeError(
                    f"CISIA unavailable after {MAX_RETRIES} attempts."
                ) from e

        except RuntimeError:
            raise

        wait_time = min(2 ** attempt, 30)

        print(f"Retrying in {wait_time} seconds...")
        time.sleep(wait_time)

    raise RuntimeError("Unable to retrieve CISIA calendar.")


# =====================================
# GET CISIA SLOTS
# =====================================

def get_slots():

    html = fetch_cisia_page()

    soup = BeautifulSoup(html, "html.parser")

    slots = {}

    for row in soup.find_all("tr"):

        cells = [
            cell.get_text(" ", strip=True)
            for cell in row.find_all(["td", "th"])
        ]

        if len(cells) < 8:
            continue

        cells = cells[-8:]

        modality = cells[0]
        university = cells[1]
        city = cells[3]
        deadline = cells[4]
        seats_text = cells[5]
        status = cells[6]
        test_date = cells[7]

        if not re.search(r"\d{2}/\d{2}/\d{4}", test_date):
            continue

        match = re.search(r"\d+", seats_text)
        seats = int(match.group()) if match else 0

        available = (
            seats > 0
            or "POSTI DISPONIBILI" in status.upper()
        )

        key = "|".join([
            modality,
            university,
            city,
            deadline,
            test_date
        ])

        slots[key] = {
            "university": university,
            "city": city,
            "date": test_date,
            "seats": seats,
            "status": status,
            "available": available
        }

    if not slots:
        raise RuntimeError(
            "Could not read CISIA calendar. "
            "The website may be unavailable or its HTML structure "
            "may have changed. Previous state has been preserved."
        )

    return slots


# =====================================
# LOAD PREVIOUS STATE
# =====================================

def load_previous_state():

    if not os.path.exists(STATE_FILE):
        return None

    with open(STATE_FILE, "r", encoding="utf-8") as f:
        previous = json.load(f)

    if not isinstance(previous, dict):
        raise RuntimeError("Invalid state.json format.")

    return previous


# =====================================
# SAVE CURRENT STATE SAFELY
# =====================================

def save_state(current):

    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as f:

        json.dump(
            current,
            f,
            indent=2,
            ensure_ascii=False
        )

        f.flush()
        os.fsync(f.fileno())

    os.replace(temp_file, STATE_FILE)


# =====================================
# MAIN MONITOR
# =====================================

def main():

    # Telegram connection test
    if TEST_TELEGRAM:

        send_telegram(
            "CENT-S BOT TEST\n\n"
            "Telegram connection successful!\n"
            "Your CENT-S Slot Hunter is ready."
        )

        print("Telegram test message sent successfully.")
        return

    # Retrieve current CISIA data
    # Any failure here stops execution BEFORE state is modified.

    current = get_slots()

    print(f"Successfully checked {len(current)} slots.")

    # Load previous data

    previous = load_previous_state()

    # First run: save baseline

    if previous is None:

        save_state(current)

        print("First run: baseline state saved.")
        print("Alerts will start when new availability is detected.")

        return

    # Compare current and previous data

    alerts_sent = 0

    for key, slot in current.items():

        old = previous.get(key, {})

        newly_available = (
            slot["available"]
            and not old.get("available", False)
        )

        more_seats = (
            slot["seats"] > old.get("seats", 0)
            and slot["available"]
        )

        if newly_available or more_seats:

            message = (
                "CENT-S SLOT ALERT!\n\n"
                f"University: {slot['university']}\n"
                f"City: {slot['city']}\n"
                f"Test date: {slot['date']}\n"
                f"Available seats: {slot['seats']}\n"
                f"Status: {slot['status']}\n\n"
                "Check the official website:\n"
                f"{URL}"
            )

            # If Telegram fails, execution stops.
            # State is NOT updated, so the alert can be retried.

            send_telegram(message)

            alerts_sent += 1

            print(
                f"ALERT SENT: {slot['university']} "
                f"- {slot['date']}"
            )

    # Save only after successful checking and notifications

    save_state(current)

    print(
        f"Monitoring completed. "
        f"Alerts sent: {alerts_sent}"
    )


# =====================================
# RUN
# =====================================

if __name__ == "__main__":

    try:
        main()

    except Exception as e:

        print(f"MONITORING ERROR: {type(e).__name__}: {e}")

        raise
