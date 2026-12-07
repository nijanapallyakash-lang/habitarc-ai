import os
import sqlite3

os.makedirs("instance", exist_ok=True)
db_path = os.path.join("instance", "habitarc.db")

# Remove old DB so we start with a clean schema and fresh demo data
if os.path.exists(db_path):
    os.remove(db_path)

conn = sqlite3.connect(db_path)
cur = conn.cursor()

cur.executescript("""
CREATE TABLE users (
    id INTEGER NOT NULL,
    username VARCHAR(80) NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (username)
);

CREATE TABLE habits (
    id INTEGER NOT NULL,
    name VARCHAR(120) NOT NULL,
    category VARCHAR(50) NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE TABLE habit_logs (
    id INTEGER NOT NULL,
    timestamp DATETIME,
    status BOOLEAN,
    notes VARCHAR(255),
    habit_id INTEGER NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(habit_id) REFERENCES habits (id)
);

INSERT INTO users (id, username) VALUES (1, 'demo_user');

INSERT INTO habits (id, name, category, user_id) VALUES
    (1, 'Deep Work / Study', 'Productivity', 1),
    (2, 'Morning Run', 'Health', 1),
    (3, 'Evening Meditation', 'Mindfulness', 1);

INSERT INTO habit_logs (id, timestamp, status, notes, habit_id) VALUES
    (1, '2026-12-01 08:30:00', 1, 'Completed 90-minute CPSC 8985 capstone block', 1),
    (2, '2026-12-01 19:45:00', 1, '10-minute mindfulness session before sleep', 3),
    (3, '2026-12-02 07:15:00', 1, '3-mile brisk run in the morning', 2),
    (4, '2026-12-02 09:00:00', 1, 'Completed backend API and database verification', 1),
    (5, '2026-12-03 07:30:00', 1, 'Morning run completed before demo prep', 2),
    (6, '2026-12-03 09:15:00', 1, 'Live demo walkthrough and DB check-in', 1);
""")

conn.commit()
print("Clean database created at:", os.path.abspath(db_path))
print("Users:", cur.execute("SELECT * FROM users").fetchall())
print("Habits:", cur.execute("SELECT * FROM habits").fetchall())
print("Habit Logs:", cur.execute("SELECT * FROM habit_logs").fetchall())
conn.close()