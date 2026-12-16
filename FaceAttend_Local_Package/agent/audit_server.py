import requests
import json

def run_audit():
    print("=" * 60)
    print("       FACEATTEND LIVE SERVER AUDIT REPORT")
    print("=" * 60)
    
    base_url = "https://api.faceattend.example.com"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    secret = "FA-loc-428efc8a8c18467b81dd2e1f8eda8c8f"

    # Test 1: Employee Sync Endpoint
    print("\n[TEST 1] Sync Employees Endpoint (/api/v1/sync-employees)")
    try:
        import http_client
        r1 = http_client.session.get(f"{base_url}/api/v1/sync-employees", params={"secret": secret}, headers=headers, timeout=8)
        print(f" -> HTTP Status Code: {r1.status_code}")
        if r1.status_code == 200:
            data = r1.json()
            employees = data.get("employees", [])
            print(f" -> Result: SUCCESS (Found {len(employees)} active employee(s))")
            for emp in employees:
                print(f"    - ID: {emp.get('id')}, Name: {emp.get('full_name')}")
                print(f"      Photo URL: {emp.get('photo_url')}")
        else:
            print(f" -> Result: FAILED — {r1.text[:200]}")
    except Exception as e:
        print(f" -> Result: ERROR — {e}")

    # Test 2: Attendance Log + CSRF Test
    print("\n[TEST 2] Attendance Logging & CSRF Exemption (/api/v1/log-attendance)")
    try:
        payload = {
            "employee_id": 1,
            "event_type": "check_in",
            "confidence": 0.95,
            "camera_id": "audit_verify",
            "secret": secret,
            "timestamp": "2026-07-26 14:44:00"
        }
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "application/json"
        
        import http_client
        r2 = http_client.session.post(f"{base_url}/api/v1/log-attendance", json=payload, headers=headers, timeout=8)
        print(f" -> HTTP Status Code: {r2.status_code}")
        if r2.status_code == 200:
            print(" -> Result: SUCCESS! HTTP 419 CSRF Issue is 100% FIXED on cPanel!")
            print(f" -> Server Output: {r2.json()}")
        elif r2.status_code == 419:
            print(" -> Result: ACTION REQUIRED! HTTP 419 CSRF Mismatch.")
            print("    Please ensure app.php is moved into the /bootstrap/ folder on cPanel.")
        else:
            print(f" -> Result: HTTP {r2.status_code} — {r2.text[:200]}")
    except Exception as e:
        print(f" -> Result: ERROR — {e}")

    print("\n" + "=" * 60)

if __name__ == "__main__":
    run_audit()
