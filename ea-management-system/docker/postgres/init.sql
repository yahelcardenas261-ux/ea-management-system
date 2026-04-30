-- =============================================================================
-- EA University Group Management System
-- init.sql: DDL, Constraints, Triggers, Stored Procedures
-- =============================================================================

-- ─────────────────────────────────────────────────────────────────────────────
-- EXTENSIONS
-- ─────────────────────────────────────────────────────────────────────────────
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";


-- =============================================================================
-- SECTION 1: CORE TABLES (3NF)
-- =============================================================================

-- Cause areas for projects and grants (lookup table)
CREATE TABLE cause_areas (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL UNIQUE   -- e.g. 'Global Health', 'Existential Risks'
);

-- Members of the EA chapter
CREATE TABLE members (
    id                  SERIAL PRIMARY KEY,
    full_name           VARCHAR(150) NOT NULL,
    email               VARCHAR(150) NOT NULL UNIQUE,
    major               VARCHAR(100),
    enrollment_date     DATE NOT NULL DEFAULT CURRENT_DATE,
    -- Current engagement level (denormalized for fast reads; history tracked separately)
    current_level       VARCHAR(30) NOT NULL DEFAULT 'Observer'
                            CHECK (current_level IN ('Observer','Active','Core Organizer','Alumni')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Historical engagement level tracking (SCD Type 2)
CREATE TABLE member_engagement_history (
    id          SERIAL PRIMARY KEY,
    member_id   INT NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    level       VARCHAR(30) NOT NULL
                    CHECK (level IN ('Observer','Active','Core Organizer','Alumni')),
    start_date  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    end_date    TIMESTAMPTZ,           -- NULL means "current"
    CONSTRAINT no_overlap UNIQUE (member_id, start_date)
);

-- Events (Workshops or Reading Groups)
CREATE TABLE events (
    id              SERIAL PRIMARY KEY,
    title           VARCHAR(200) NOT NULL,
    event_type      VARCHAR(30) NOT NULL
                        CHECK (event_type IN ('Workshop','Reading Group')),
    event_date      DATE NOT NULL,
    max_capacity    INT NOT NULL CHECK (max_capacity > 0),
    organizer_id    INT REFERENCES members(id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Attendance (many-to-many: members ↔ events)
CREATE TABLE attendance (
    id          SERIAL PRIMARY KEY,
    member_id   INT NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    event_id    INT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    registered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT unique_attendance UNIQUE (member_id, event_id)
);

-- Master financial account for the chapter
CREATE TABLE chapter_account (
    id          SERIAL PRIMARY KEY,
    balance     NUMERIC(12,2) NOT NULL DEFAULT 10000.00
                    CHECK (balance >= 0),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- High-Impact Projects
CREATE TABLE projects (
    id              SERIAL PRIMARY KEY,
    title           VARCHAR(200) NOT NULL,
    description     TEXT,
    cause_area_id   INT REFERENCES cause_areas(id) ON DELETE SET NULL,
    lead_member_id  INT REFERENCES members(id) ON DELETE SET NULL,
    allocated_budget NUMERIC(12,2) NOT NULL DEFAULT 0.00,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Grants allocated to projects
CREATE TABLE grants (
    id          SERIAL PRIMARY KEY,
    project_id  INT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    amount      NUMERIC(12,2) NOT NULL CHECK (amount > 0),
    cause_area_id INT REFERENCES cause_areas(id) ON DELETE SET NULL,
    granted_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Audit log for all financial movements (ACID trail)
CREATE TABLE audit_log (
    id              SERIAL PRIMARY KEY,
    event_type      VARCHAR(50) NOT NULL,   -- e.g. 'GRANT_ALLOCATED', 'BALANCE_DEDUCTED'
    project_id      INT REFERENCES projects(id),
    grant_id        INT REFERENCES grants(id),
    amount          NUMERIC(12,2),
    balance_before  NUMERIC(12,2),
    balance_after   NUMERIC(12,2),
    performed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    notes           TEXT
);


-- =============================================================================
-- SECTION 2: INDEXES
-- =============================================================================

CREATE INDEX idx_attendance_member   ON attendance(member_id);
CREATE INDEX idx_attendance_event    ON attendance(event_id);
CREATE INDEX idx_engagement_member   ON member_engagement_history(member_id);
CREATE INDEX idx_engagement_level    ON member_engagement_history(level);
CREATE INDEX idx_grants_project      ON grants(project_id);
CREATE INDEX idx_grants_cause        ON grants(cause_area_id);
CREATE INDEX idx_events_date         ON events(event_date);
CREATE INDEX idx_events_type         ON events(event_type);


-- =============================================================================
-- SECTION 3: TRIGGER — Enforce Event Capacity
-- =============================================================================

CREATE OR REPLACE FUNCTION check_event_capacity()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_capacity   INT;
    v_registered INT;
    v_event_date DATE;
BEGIN
    SELECT max_capacity, event_date
      INTO v_capacity, v_event_date
      FROM events
     WHERE id = NEW.event_id;

    -- Rule 1: Cannot register for a future event
    IF v_event_date > CURRENT_DATE THEN
        RAISE EXCEPTION
            'Cannot register attendance for a future event (event_date: %)', v_event_date;
    END IF;

    -- Rule 2: Capacity check
    SELECT COUNT(*) INTO v_registered
      FROM attendance
     WHERE event_id = NEW.event_id;

    IF v_registered >= v_capacity THEN
        RAISE EXCEPTION
            'Event % has reached its maximum capacity of % attendees',
            NEW.event_id, v_capacity;
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_check_event_capacity
BEFORE INSERT ON attendance
FOR EACH ROW EXECUTE FUNCTION check_event_capacity();


-- =============================================================================
-- SECTION 4: TRIGGER — Auto-update Member Engagement Level (Observer → Active)
-- =============================================================================
-- Rule: attending 3 events within 90 days of enrollment → Active

CREATE OR REPLACE FUNCTION auto_promote_to_active()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_current_level  VARCHAR(30);
    v_enrollment     DATE;
    v_event_count    INT;
BEGIN
    SELECT current_level, enrollment_date
      INTO v_current_level, v_enrollment
      FROM members
     WHERE id = NEW.member_id;

    -- Only promote Observers, not anyone already higher
    IF v_current_level <> 'Observer' THEN
        RETURN NEW;
    END IF;

    -- Count events attended within 90 days of enrollment
    SELECT COUNT(*)
      INTO v_event_count
      FROM attendance a
      JOIN events e ON e.id = a.event_id
     WHERE a.member_id = NEW.member_id
       AND e.event_date <= v_enrollment + INTERVAL '90 days';

    -- +1 because this INSERT hasn't committed yet; check >= 2 (will be 3 after commit)
    IF v_event_count >= 2 THEN
        -- Close current history record
        UPDATE member_engagement_history
           SET end_date = NOW()
         WHERE member_id = NEW.member_id
           AND end_date IS NULL;

        -- Open new record
        INSERT INTO member_engagement_history (member_id, level, start_date)
        VALUES (NEW.member_id, 'Active', NOW());

        -- Update denormalized column
        UPDATE members SET current_level = 'Active' WHERE id = NEW.member_id;
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_auto_promote_active
AFTER INSERT ON attendance
FOR EACH ROW EXECUTE FUNCTION auto_promote_to_active();


-- =============================================================================
-- SECTION 5: TRIGGER — Prevent Grant if Insufficient Funds
-- =============================================================================

CREATE OR REPLACE FUNCTION check_grant_funds()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_balance NUMERIC(12,2);
BEGIN
    SELECT balance INTO v_balance FROM chapter_account LIMIT 1;

    IF v_balance < NEW.amount THEN
        RAISE EXCEPTION
            'Insufficient chapter funds. Balance: $%, Requested: $%',
            v_balance, NEW.amount;
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_check_grant_funds
BEFORE INSERT ON grants
FOR EACH ROW EXECUTE FUNCTION check_grant_funds();


-- =============================================================================
-- SECTION 6: STORED PROCEDURE — AllocateGrant (ACID)
-- =============================================================================

CREATE OR REPLACE PROCEDURE allocate_grant(
    p_project_id    INT,
    p_amount        NUMERIC(12,2),
    p_cause_area_id INT DEFAULT NULL
)
LANGUAGE plpgsql AS $$
DECLARE
    v_balance_before NUMERIC(12,2);
    v_balance_after  NUMERIC(12,2);
    v_grant_id       INT;
    v_account_id     INT;
BEGIN
    -- Lock the account row for update (prevents race conditions)
    SELECT id, balance
      INTO v_account_id, v_balance_before
      FROM chapter_account
     LIMIT 1
       FOR UPDATE;

    -- Validate project exists
    IF NOT EXISTS (SELECT 1 FROM projects WHERE id = p_project_id) THEN
        RAISE EXCEPTION 'Project % does not exist', p_project_id;
    END IF;

    -- Insert grant (trg_check_grant_funds fires here; will ROLLBACK if insufficient)
    INSERT INTO grants (project_id, amount, cause_area_id)
    VALUES (p_project_id, p_amount, p_cause_area_id)
    RETURNING id INTO v_grant_id;

    -- Deduct from master account
    v_balance_after := v_balance_before - p_amount;

    UPDATE chapter_account
       SET balance    = v_balance_after,
           updated_at = NOW()
     WHERE id = v_account_id;

    -- Update project allocated budget
    UPDATE projects
       SET allocated_budget = allocated_budget + p_amount
     WHERE id = p_project_id;

    -- Write audit log
    INSERT INTO audit_log (
        event_type, project_id, grant_id,
        amount, balance_before, balance_after, notes
    ) VALUES (
        'GRANT_ALLOCATED', p_project_id, v_grant_id,
        p_amount, v_balance_before, v_balance_after,
        FORMAT('Grant #%s allocated to project #%s', v_grant_id, p_project_id)
    );

    RAISE NOTICE 'Grant allocated successfully. New balance: $%', v_balance_after;
END;
$$;


-- =============================================================================
-- SECTION 7: SEED DATA
-- =============================================================================

-- Cause areas
INSERT INTO cause_areas (name) VALUES
    ('Global Health'),
    ('Existential Risks'),
    ('Animal Welfare'),
    ('Community Building'),
    ('AI Safety');

-- Initialize master account with $10,000 seed
INSERT INTO chapter_account (balance) VALUES (10000.00);
