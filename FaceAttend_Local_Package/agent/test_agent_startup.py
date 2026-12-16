import os
import sys

# Ensure current script folder is in sys.path for embedded Python
_current_dir = os.path.dirname(os.path.abspath(__file__))
if _current_dir not in sys.path:
    sys.path.insert(0, _current_dir)

import traceback
try:
    import config
    print("[1] Config loaded successfully")
    print("    DATABASE_URL =", config.DATABASE_URL)
    import database
    print("[2] Database module loaded successfully")
    print("    Testing database connection...")
    db_ok = database.test_connection()
    print("    Database connection status:", db_ok)
    from detector import FaceDetector
    print("[3] Detector module loaded successfully")
    from attendance import AttendanceEngine
    print("[4] AttendanceEngine loaded successfully")
    print("All core agent modules loaded without errors!")
except Exception as e:
    print("EXCEPTION OCCURRED:")
    traceback.print_exc()
