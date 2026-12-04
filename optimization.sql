-- Запускать после seed.py: SET search_path устанавливается через подключение app.db.
CREATE INDEX IF NOT EXISTS appointments_active_specialist_start_idx
    ON appointments (specialist_id, start_at) INCLUDE (end_at)
    WHERE status <> 'cancelled';
CREATE INDEX IF NOT EXISTS slots_specialist_start_idx ON slots (specialist_id, start_at);
ANALYZE appointments;
ANALYZE slots;
