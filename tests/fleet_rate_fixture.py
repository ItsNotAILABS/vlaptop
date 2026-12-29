"""Deterministic test-only control for the real persisted quota bucket."""
def set_rate(fleet, grant_id, minute, count):
    with fleet.db() as db:
        db.execute("INSERT INTO grant_rate(grant_id,minute,count) VALUES(?,?,?) ON CONFLICT(grant_id) DO UPDATE SET minute=excluded.minute,count=excluded.count",(grant_id,minute,count))

def clear_rate(fleet, grant_id):
    with fleet.db() as db:
        db.execute("DELETE FROM grant_rate WHERE grant_id=?",(grant_id,))
