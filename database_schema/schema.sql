-- =============================================================
-- AI Face Recognition Attendance System — Database Schema
-- MySQL 8.0+
-- =============================================================
-- Run once to create the database and all tables:
--   mysql -u root -p < database/schema.sql
-- =============================================================

CREATE DATABASE IF NOT EXISTS attendance_db
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE attendance_db;

-- =============================================================
-- employees
-- =============================================================
CREATE TABLE IF NOT EXISTS employees (
    id              INT UNSIGNED  NOT NULL AUTO_INCREMENT,
    full_name       VARCHAR(255)  NOT NULL,
    department      VARCHAR(100)  DEFAULT NULL,
    -- ArcFace embedding: JSON array of 512 float32 values (~3.5 KB)
    face_embedding  LONGTEXT      NOT NULL,
    photo_path      VARCHAR(500)  DEFAULT NULL,
    is_active       TINYINT(1)    NOT NULL DEFAULT 1,
    created_at      TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    INDEX idx_employees_active (is_active),
    INDEX idx_employees_name   (full_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- =============================================================
-- attendance_logs
-- =============================================================
CREATE TABLE IF NOT EXISTS attendance_logs (
    id               INT UNSIGNED NOT NULL AUTO_INCREMENT,
    employee_id      INT UNSIGNED NOT NULL,
    event_type       ENUM('check_in','check_out') NOT NULL,
    timestamp        DATETIME     NOT NULL,
    camera_id        VARCHAR(50)  NOT NULL DEFAULT 'cam_01',
    confidence_score FLOAT        NOT NULL,
    created_at       TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE,
    INDEX idx_logs_employee_date (employee_id, timestamp),
    INDEX idx_logs_date          (timestamp),
    INDEX idx_logs_event_type    (event_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- =============================================================
-- users  (dashboard login accounts)
-- =============================================================
CREATE TABLE IF NOT EXISTS users (
    id              INT UNSIGNED NOT NULL AUTO_INCREMENT,
    name            VARCHAR(255) NOT NULL,
    email           VARCHAR(255) NOT NULL,
    password        VARCHAR(255) NOT NULL,
    role            ENUM('admin','hr','viewer') NOT NULL DEFAULT 'hr',
    remember_token  VARCHAR(100) DEFAULT NULL,
    created_at      TIMESTAMP    DEFAULT NULL,
    updated_at      TIMESTAMP    DEFAULT NULL,

    PRIMARY KEY (id),
    UNIQUE KEY uq_users_email (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- =============================================================
-- Seed: Default admin account
-- Password: admin123  (bcrypt)
-- CHANGE THIS IN PRODUCTION:
--   php artisan tinker
--   >>> bcrypt('your_new_password')
-- =============================================================
INSERT IGNORE INTO users (name, email, password, role, created_at, updated_at)
VALUES (
    'System Admin',
    'admin@company.com',
    '$2y$12$92IXUNpkjO0rOQ5byMi.Ye4oKoEa3Ro9llC/.og/at2.uheWG/igi',
    'admin',
    NOW(),
    NOW()
);
