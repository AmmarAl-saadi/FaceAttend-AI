import os
import json
from datetime import datetime, timezone, time as dtime
from typing import Optional, List, Any

def utcnow() -> datetime:
    """Returns timezone-naive UTC datetime compatible with SQLite."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

from sqlalchemy import (
    create_engine, Column, Integer, String, Text, Float, Boolean, 
    DateTime, ForeignKey, select, func, or_, and_, event
)
from sqlalchemy.orm import (
    declarative_base, sessionmaker, relationship, scoped_session, Session
)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("FACEATTEND_DATA_DIR") or os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "database.sqlite")

# If custom DATA_DIR does not have database.sqlite yet, but default template exists, copy clean template
_default_db = os.path.join(BASE_DIR, "data", "database.sqlite")
if not os.path.exists(DB_PATH) and os.path.exists(_default_db) and os.path.abspath(DATA_DIR) != os.path.abspath(os.path.join(BASE_DIR, "data")):
    try:
        import shutil
        shutil.copy2(_default_db, DB_PATH)
    except Exception:
        pass

# Enable SQLite Write-Ahead Logging (WAL) and memory caching for ultra-fast concurrent writes and reads
engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 30.0},
    echo=False
)

@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA cache_size=-64000;")  # 64MB RAM cache for SQLite
    cursor.execute("PRAGMA mmap_size=268435456;") # 256MB memory mapped I/O
    cursor.execute("PRAGMA temp_store=MEMORY;")
    cursor.execute("PRAGMA foreign_keys=OFF;")
    cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class Setting(Base):
    __tablename__ = "settings"
    key = Column(String(191), primary_key=True)
    value = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    @classmethod
    def get(cls, db, key: str, default: Optional[str] = None) -> Optional[str]:
        item = db.query(cls).filter(cls.key == key).first()
        return item.value if item and item.value is not None else default

    @classmethod
    def set(cls, db, key: str, value: Optional[Any]):
        item = db.query(cls).filter(cls.key == key).first()
        if item:
            item.value = str(value) if value is not None else None
            item.updated_at = utcnow()
        else:
            item = cls(key=key, value=str(value) if value is not None else None)
            db.add(item)
        db.commit()

    @classmethod
    def set_many(cls, db, mapping: dict):
        """Batch update settings in a single atomic transaction for instant speed."""
        keys = list(mapping.keys())
        existing = {item.key: item for item in db.query(cls).filter(cls.key.in_(keys)).all()}
        now = utcnow()
        for k, v in mapping.items():
            val_str = str(v) if v is not None else None
            if k in existing:
                existing[k].value = val_str
                existing[k].updated_at = now
            else:
                db.add(cls(key=k, value=val_str, created_at=now, updated_at=now))
        db.commit()


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    email = Column(String(255), unique=True, nullable=False)
    password = Column(String(255), nullable=False)
    role = Column(String(50), default="admin") # admin, reception, manager, viewer
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True)
    account_type: Any = Column(String(50), default="both") # attendance, hospitality, both
    pin_code: Any = Column(String(20), nullable=True) # 4-digit quick unlock PIN for reception terminal
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    branch = relationship("Branch", back_populates="users")

    def is_admin(self) -> bool:
        return (self.role or "").lower() in ["admin", "owner", "superadmin"]

    def is_reception(self) -> bool:
        return (self.role or "").lower() in ["reception", "receptionist", "hostess"]

    @property
    def role_badge_class(self) -> str:
        if self.is_admin():
            return "badge-admin"
        return "badge-reception"

    @property
    def role_label(self) -> str:
        if self.is_admin():
            return "Administrator"
        if self.is_reception():
            return "Front-Desk Reception"
        return (self.role or "Staff").capitalize()

    @property
    def full_name(self) -> str:
        return str(self.name or "")

    def is_hospitality_only(self) -> bool:
        return True

    def is_attendance_only(self) -> bool:
        return False

    def has_attendance_access(self) -> bool:
        return False

    def has_hospitality_access(self) -> bool:
        return True


class Branch(Base):
    __tablename__ = "branches"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    address = Column(String(255), nullable=True)
    city = Column(String(100), nullable=True)
    api_key = Column(String(100), nullable=True)
    video_source_checkin = Column(String(255), nullable=True)
    video_source_checkout = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    users = relationship("User", back_populates="branch")
    employees = relationship("Employee", back_populates="branch")
    guests = relationship("Guest", back_populates="branch")


class Shift(Base):
    __tablename__ = "shifts"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    start_time = Column(String(10), nullable=False, default="09:00")
    end_time = Column(String(10), nullable=False, default="17:00")
    grace_minutes = Column(Integer, default=15)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    employees = relationship("Employee", back_populates="shift")


class Employee(Base):
    __tablename__ = "employees"
    id = Column(Integer, primary_key=True, autoincrement=True)
    person_type = Column(String(50), default="Employee")
    full_name = Column(String(255), nullable=False)
    employee_code = Column(String(50), nullable=True)
    department = Column(String(100), nullable=True)
    position = Column(String(100), nullable=True)
    pay_type = Column(String(50), default="monthly") # monthly, hourly
    hourly_rate = Column(Float, default=0.0)
    base_salary = Column(Float, default=0.0)
    overtime_rate_multiplier = Column(Float, default=1.5)
    currency = Column(String(10), default="USD")
    face_embedding = Column(Text, nullable=True) # JSON list or list of lists
    photo_path = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True)
    shift_id = Column(Integer, ForeignKey("shifts.id"), nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    branch = relationship("Branch", back_populates="employees")
    shift = relationship("Shift", back_populates="employees")
    attendance_logs = relationship("AttendanceLog", back_populates="employee", cascade="all, delete-orphan")
    leaves = relationship("Leave", back_populates="employee", cascade="all, delete-orphan")

    @property
    def has_embedding(self) -> bool:
        return bool(self.face_embedding and self.face_embedding != "[]")

    @property
    def initials(self) -> str:
        parts = (self.full_name or "").strip().split()
        if not parts:
            return "?"
        init = parts[0][0].upper()
        if len(parts) > 1:
            init += parts[-1][0].upper()
        return init


class AttendanceLog(Base):
    __tablename__ = "attendance_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    event_type = Column(String(50), nullable=False) # check_in, check_out
    timestamp = Column(DateTime, nullable=False, default=utcnow)
    camera_id = Column(String(100), default="cam_check_in")
    confidence_score = Column(Float, default=1.0)
    snapshot_path = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=utcnow)

    employee = relationship("Employee", back_populates="attendance_logs")

    @property
    def event_label(self) -> str:
        return "Check In" if self.event_type == "check_in" else "Check Out"

    @property
    def event_badge_class(self) -> str:
        return "badge-checkin" if self.event_type == "check_in" else "badge-checkout"


class Guest(Base):
    __tablename__ = "guests"
    id = Column(Integer, primary_key=True, autoincrement=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True)
    full_name = Column(String(255), nullable=False)
    phone = Column(String(50), nullable=True)
    email = Column(String(100), nullable=True)
    nationality = Column(String(100), nullable=True)
    property_type = Column(String(50), default="restaurant") # restaurant, hotel
    vip_level = Column(String(50), default="gold") # bronze, silver, gold, platinum
    face_embedding = Column(Text, nullable=True)
    photo_path = Column(String(255), nullable=True)
    notes = Column(Text, nullable=True)
    preferred_room_type = Column(String(100), nullable=True)
    preferred_table = Column(String(100), nullable=True)
    dietary_restrictions = Column(String(255), nullable=True)
    beverage_preferences = Column(String(255), nullable=True)
    linked_guests = Column(String(255), nullable=True) # Linked party/family/delegates e.g. "Wife (Sarah), Partner (David)"
    favorite_dishes = Column(Text, nullable=True) # e.g. "Wagyu Ribeye (Medium), Truffle Pasta"
    allergies = Column(Text, nullable=True) # e.g. "Peanuts, Shellfish"
    seating_preference = Column(String(255), nullable=True) # e.g. "Window Booth, Quiet Corner"
    special_dates = Column(String(255), nullable=True) # e.g. "Birthday: March 15, Anniversary: Nov 10"
    greeting_guide = Column(Text, nullable=True) # Personalized instructions for greeting
    total_visits = Column(Integer, default=0)
    last_seen_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    branch = relationship("Branch", back_populates="guests")
    visits = relationship("GuestVisit", back_populates="guest", cascade="all, delete-orphan", order_by="desc(GuestVisit.visited_at)")
    orders = relationship("GuestOrder", back_populates="guest", cascade="all, delete-orphan", order_by="desc(GuestOrder.order_date)")

    def vip_badge_color(self) -> str:
        return {
            "bronze": "#CD7F32",
            "silver": "#C0C0C0",
            "gold": "#FFD700",
            "platinum": "#E5E4E2"
        }.get((self.vip_level or "").lower(), "#6b7280")

    def vip_badge_class(self) -> str:
        return f"vip-{(self.vip_level or 'none').lower()}"

    def vip_label(self) -> str:
        return {
            "bronze": "Bronze VIP",
            "silver": "Silver VIP",
            "gold": "Gold VIP",
            "platinum": "Platinum VIP"
        }.get((self.vip_level or "").lower(), "VIP Guest")

    @property
    def total_spend(self) -> float:
        return round(sum(o.total_amount or 0.0 for o in self.orders), 2)

    @property
    def top_dishes(self) -> List[str]:
        raw_favs = str(self.favorite_dishes or "").strip()
        if raw_favs:
            import re
            return [d.strip() for d in re.split(r'[,;\n]+', raw_favs) if d.strip()]
        # Aggregate from orders
        counts = {}
        for o in self.orders:
            for item in o.items_list:
                cleaned = item.split('(')[0].strip()
                if cleaned:
                    counts[cleaned] = counts.get(cleaned, 0) + 1
        sorted_items = sorted(counts.items(), key=lambda x: x[1], reverse=True)
        return [item[0] for item in sorted_items[:6]]


class GuestOrder(Base):
    __tablename__ = "guest_orders"
    id = Column(Integer, primary_key=True, autoincrement=True)
    guest_id = Column(Integer, ForeignKey("guests.id"), nullable=False)
    order_date = Column(DateTime, nullable=False, default=utcnow)
    order_type = Column(String(50), default="Dinner") # Dinner, Lunch, Lounge / Bar, Room Service, Breakfast, Special Event
    items_ordered = Column(Text, nullable=False) # e.g. "Wagyu Ribeye (Medium), Truffle Fries, Sparkling Water"
    special_requests = Column(Text, nullable=True) # e.g. "No onions, extra dressing on side"
    table_or_room = Column(String(100), nullable=True) # e.g. "Table 16", "Suite 401"
    total_amount = Column(Float, default=0.0)
    currency = Column(String(10), default="USD")
    staff_server = Column(String(100), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    guest = relationship("Guest", back_populates="orders")

    @property
    def items_list(self) -> List[str]:
        raw_items = str(self.items_ordered or "").strip()
        if not raw_items:
            return []
        import re
        parts = re.split(r'[,;\n]+', raw_items)
        return [p.strip() for p in parts if p.strip()]


class GuestVisit(Base):
    __tablename__ = "guest_visits"
    id = Column(Integer, primary_key=True, autoincrement=True)
    guest_id = Column(Integer, ForeignKey("guests.id"), nullable=False)
    visited_at = Column(DateTime, nullable=False, default=utcnow)
    match_confidence = Column(Float, default=1.0)
    snapshot_path = Column(String(255), nullable=True)
    staff_note = Column(Text, nullable=True)
    camera_id = Column(String(100), default="cam_check_in")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    guest = relationship("Guest", back_populates="visits")

    @property
    def confidence_score(self) -> float:
        val = getattr(self, "match_confidence", None)
        try:
            return float(val) if val is not None else 1.0
        except (ValueError, TypeError):
            return 1.0

    @confidence_score.setter
    def confidence_score(self, value):
        self.match_confidence = value

    @property
    def notes(self) -> str:
        return str(self.staff_note) if self.staff_note is not None else ""

    @notes.setter
    def notes(self, value):
        self.staff_note = value


class UnknownFace(Base):
    __tablename__ = "unknown_faces"
    id = Column(Integer, primary_key=True, autoincrement=True)
    branch_id = Column(Integer, nullable=True)
    camera_id = Column(String(100), default="cam_check_in")
    snapshot_path = Column(String(255), nullable=False)
    embedding = Column(Text, nullable=True)
    det_score = Column(Float, default=0.0)
    captured_at = Column(DateTime, nullable=False, default=utcnow)
    is_resolved = Column(Boolean, default=False)
    auto_assigned_at = Column(DateTime, nullable=True)
    auto_assigned_to = Column(Integer, nullable=True)
    auto_assigned_sim = Column(Float, nullable=True)

    @property
    def timestamp(self) -> datetime:
        return self.captured_at if isinstance(self.captured_at, datetime) else utcnow()

    @timestamp.setter
    def timestamp(self, value):
        self.captured_at = value

    @property
    def clarity_score(self) -> float:
        val = getattr(self, "det_score", None)
        try:
            return float(val) if val is not None else 0.0
        except (ValueError, TypeError):
            return 0.0

    @clarity_score.setter
    def clarity_score(self, value):
        self.det_score = value

    @property
    def face_embedding(self) -> str:
        return str(self.embedding) if self.embedding is not None else ""

    @face_embedding.setter
    def face_embedding(self, value):
        self.embedding = value


class LiveEvent(Base):
    __tablename__ = "live_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    type = Column(String(50), nullable=False) # check_in, guest_seen, unknown_face
    payload = Column(Text, nullable=False) # JSON
    created_at = Column(DateTime, default=utcnow)


class Leave(Base):
    __tablename__ = "leaves"
    id = Column(Integer, primary_key=True, autoincrement=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    start_date = Column(String(20), nullable=False)
    end_date = Column(String(20), nullable=False)
    leave_type = Column(String(50), default="annual") # annual, sick, unpaid, emergency
    reason = Column(Text, nullable=True)
    status = Column(String(50), default="approved") # approved, pending, rejected
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    employee = relationship("Employee", back_populates="leaves")

    @property
    def leave_type_label(self) -> str:
        return (self.leave_type or "").capitalize()

    @property
    def status_badge_class(self) -> str:
        st = (self.status or "approved").lower()
        if st == "approved":
            return "leave-badge-approved"
        elif st == "rejected":
            return "leave-badge-rejected"
        return "leave-badge-pending"


class AttendanceRule(Base):
    __tablename__ = "attendance_rules"
    id = Column(Integer, primary_key=True, autoincrement=True)
    branch_id = Column(Integer, nullable=True)
    monthly_working_days = Column(Integer, default=26)
    standard_daily_hours = Column(Float, default=8.0)
    shift_start_time = Column(String(10), default="09:00")
    shift_end_time = Column(String(10), default="17:00")
    weekend_days = Column(Text, default='["friday", "saturday"]') # JSON list
    late_grace_minutes = Column(Integer, default=15)
    early_exit_grace_minutes = Column(Integer, default=15)
    half_day_threshold_hours = Column(Float, default=4.0)
    overtime_multiplier = Column(Float, default=1.5)
    weekend_overtime_multiplier = Column(Float, default=2.0)
    unexcused_absence_penalty_days = Column(Float, default=1.0)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    @classmethod
    def get_rules(cls, db, branch_id: Optional[int] = None):
        rule = db.query(cls).filter(cls.branch_id == branch_id).first()
        if not rule:
            rule = db.query(cls).filter(cls.branch_id.is_(None)).first()
        if not rule:
            rule = cls()
            db.add(rule)
            db.commit()
            db.refresh(rule)
        return rule


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    Base.metadata.create_all(bind=engine)
    
    # Automatic non-destructive schema migration for SQLite
    import sqlite3
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        # 0. users migrations
        user_cols = [r[1] for r in cursor.execute("PRAGMA table_info(users)").fetchall()]
        if "pin_code" not in user_cols:
            cursor.execute("ALTER TABLE users ADD COLUMN pin_code VARCHAR(20)")

        # 1. leaves migrations
        leaf_cols = [r[1] for r in cursor.execute("PRAGMA table_info(leaves)").fetchall()]
        if "reason" not in leaf_cols:
            cursor.execute("ALTER TABLE leaves ADD COLUMN reason TEXT")
        if "status" not in leaf_cols:
            cursor.execute("ALTER TABLE leaves ADD COLUMN status VARCHAR(50) DEFAULT 'approved'")
            
        # 2. branches migrations
        branch_cols = [r[1] for r in cursor.execute("PRAGMA table_info(branches)").fetchall()]
        if "address" not in branch_cols:
            cursor.execute("ALTER TABLE branches ADD COLUMN address VARCHAR(255)")
        if "city" not in branch_cols:
            cursor.execute("ALTER TABLE branches ADD COLUMN city VARCHAR(100)")
            
        # 3. live_events migrations
        live_cols = [r[1] for r in cursor.execute("PRAGMA table_info(live_events)").fetchall()]
        if "type" not in live_cols:
            cursor.execute("ALTER TABLE live_events ADD COLUMN type VARCHAR(50) DEFAULT 'event'")

        # 4. guest_orders table migration
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS guest_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guest_id INTEGER NOT NULL,
            order_date DATETIME NOT NULL,
            order_type VARCHAR(50) DEFAULT 'Dinner',
            items_ordered TEXT NOT NULL,
            special_requests TEXT,
            table_or_room VARCHAR(100),
            total_amount FLOAT DEFAULT 0.0,
            currency VARCHAR(10) DEFAULT 'USD',
            staff_server VARCHAR(100),
            notes TEXT,
            created_at DATETIME,
            updated_at DATETIME,
            FOREIGN KEY(guest_id) REFERENCES guests(id) ON DELETE CASCADE
        )
        """)

        # 5. guests preference column migrations
        guest_cols = [r[1] for r in cursor.execute("PRAGMA table_info(guests)").fetchall()]
        if "favorite_dishes" not in guest_cols:
            cursor.execute("ALTER TABLE guests ADD COLUMN favorite_dishes TEXT")
        if "allergies" not in guest_cols:
            cursor.execute("ALTER TABLE guests ADD COLUMN allergies TEXT")
        if "seating_preference" not in guest_cols:
            cursor.execute("ALTER TABLE guests ADD COLUMN seating_preference VARCHAR(255)")
        if "special_dates" not in guest_cols:
            cursor.execute("ALTER TABLE guests ADD COLUMN special_dates VARCHAR(255)")
        if "greeting_guide" not in guest_cols:
            cursor.execute("ALTER TABLE guests ADD COLUMN greeting_guide TEXT")
            
        # 6. Create high-performance indexes for instant page loads
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_att_logs_timestamp ON attendance_logs(timestamp)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_att_logs_emp_type ON attendance_logs(employee_id, event_type)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_guest_visits_visited ON guest_visits(visited_at)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_unknown_captured ON unknown_faces(captured_at)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_live_events_created ON live_events(created_at)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_guest_orders_guest ON guest_orders(guest_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_guest_orders_date ON guest_orders(order_date)")
            
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[SCHEMA SYNC NOTICE] {e}")

