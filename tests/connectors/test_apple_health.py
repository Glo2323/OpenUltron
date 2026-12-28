"""Tests for AppleHealthConnector -- local HealthKit DB / export XML."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from ultron.connectors._stubs import Document
from ultron.core.registry import ConnectorRegistry

_SAMPLE_EXPORT_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<HealthData>
  <Record type="HKQuantityTypeIdentifierStepCount" \
startDate="2024-03-15 08:00:00 -0700" \
endDate="2024-03-15 08:30:00 -0700" \
value="1234" sourceName="iPhone" unit="count"/>
  <Record type="HKQuantityTypeIdentifierStepCount" \
startDate="2024-03-15 12:00:00 -0700" \
endDate="2024-03-15 12:15:00 -0700" \
value="500" sourceName="iPhone" unit="count"/>
  <Record type="HKCategoryTypeIdentifierSleepAnalysis" \
startDate="2024-03-15 22:00:00 -0700" \
endDate="2024-03-16 06:00:00 -0700" \
value="HKCategoryValueSleepAnalysisAsleepCore" sourceName="iPhone"/>
  <Record type="HKQuantityTypeIdentifierHeartRate" \
startDate="2024-03-15 09:00:00 -0700" \
value="65" unit="count/min" sourceName="iPhone"/>
  <Record type="HKQuantityTypeIdentifierHeartRate" \
startDate="2024-03-15 15:00:00 -0700" \
value="75" unit="count/min" sourceName="iPhone"/>
  <Record type="HKQuantityTypeIdentifierActiveEnergyBurned" \
startDate="2024-03-15 07:30:00 -0700" \
value="350" unit="kcal" sourceName="iPhone"/>
  <Workout workoutActivityType="HKWorkoutActivityTypeRunning" \
duration="1800" \
startDate="2024-03-15 07:00:00 -0700" \
endDate="2024-03-15 07:30:00 -0700" \
totalDistance="5.2" totalEnergyBurned="300"/>
</HealthData>
"""


def test_apple_health_registered():
    """AppleHealthConnector is discoverable via ConnectorRegistry."""
    from ultron.connectors.apple_health import AppleHealthConnector

    ConnectorRegistry.register_value("apple_health", AppleHealthConnector)
    assert ConnectorRegistry.contains("apple_health")
    cls = ConnectorRegistry.get("apple_health")
    assert cls.connector_id == "apple_health"
    assert cls.display_name == "Apple Health"
    assert cls.auth_type == "local"


def test_not_connected_no_files(tmp_path):
    """is_connected() returns False when neither data source exists."""
    from ultron.connectors.apple_health import AppleHealthConnector

    connector = AppleHealthConnector(
        export_path=str(tmp_path / "nope.xml"),
        healthkit_db_path=str(tmp_path / "nope.sqlite"),
    )
    assert connector.is_connected() is False


def test_connected_with_export(tmp_path):
    """is_connected() returns True when the export XML exists."""
    from ultron.connectors.apple_health import AppleHealthConnector

    export_file = tmp_path / "export.xml"
    export_file.write_text(_SAMPLE_EXPORT_XML, encoding="utf-8")

    connector = AppleHealthConnector(
        export_path=str(export_file),
        healthkit_db_path=str(tmp_path / "nope.sqlite"),
    )
    assert connector.is_connected() is True


def test_sync_export_xml(tmp_path):
    """Sync from export XML yields correct Documents for each data type."""
    from ultron.connectors.apple_health import AppleHealthConnector

    export_file = tmp_path / "export.xml"
    export_file.write_text(_SAMPLE_EXPORT_XML, encoding="utf-8")

    connector = AppleHealthConnector(
        export_path=str(export_file),
        healthkit_db_path=str(tmp_path / "nope.sqlite"),
    )
    docs = list(connector.sync())
    assert all(isinstance(d, Document) for d in docs)

    by_type = {}
    for d in docs:
        by_type.setdefault(d.doc_type, []).append(d)

    # Steps: two records on 2024-03-15 should be summed (1234 + 500 = 1734)
    assert "steps" in by_type
    step_doc = by_type["steps"][0]
    assert step_doc.source == "apple_health"
    step_data = json.loads(step_doc.content)
    assert step_data["steps"] == 1734
    assert "1,734" in step_doc.title

    # Sleep
    assert "sleep" in by_type
    sleep_doc = by_type["sleep"][0]
    sleep_data = json.loads(sleep_doc.content)
    assert sleep_data["total_seconds"] == 28800.0  # 8 hours
    assert "8h" in sleep_doc.title

    # Heart rate: avg of 65 and 75 = 70
    assert "heart_rate" in by_type
    hr_doc = by_type["heart_rate"][0]
    hr_data = json.loads(hr_doc.content)
    assert hr_data["avg_bpm"] == 70.0
    assert hr_data["min_bpm"] == 65.0
    assert hr_data["max_bpm"] == 75.0

    # Active energy
    assert "active_energy" in by_type
    energy_doc = by_type["active_energy"][0]
    energy_data = json.loads(energy_doc.content)
    assert energy_data["kcal"] == 350.0

    # Workout
    assert "workout" in by_type
    workout_doc = by_type["workout"][0]
    assert "Running" in workout_doc.title
    assert "5.2" in workout_doc.title
    workout_data = json.loads(workout_doc.content)
    assert workout_data["duration_seconds"] == 1800.0


def test_sync_with_since_filter(tmp_path):
    """Only records after the ``since`` date are included."""
    from ultron.connectors.apple_health import AppleHealthConnector

    export_file = tmp_path / "export.xml"
    export_file.write_text(_SAMPLE_EXPORT_XML, encoding="utf-8")

    connector = AppleHealthConnector(
        export_path=str(export_file),
        healthkit_db_path=str(tmp_path / "nope.sqlite"),
    )
    # All sample data is from 2024-03-15; filtering after that should yield nothing
    docs = list(connector.sync(since=datetime(2025, 1, 1)))
    assert len(docs) == 0


def test_daily_totals_cover_the_day_of_the_last_sync(tmp_path):
    """A sync later the same day replaces the total of the whole day."""
    from ultron.connectors.apple_health import AppleHealthConnector

    export_file = tmp_path / "export.xml"
    export_file.write_text(_SAMPLE_EXPORT_XML, encoding="utf-8")

    connector = AppleHealthConnector(
        export_path=str(export_file),
        healthkit_db_path=str(tmp_path / "nope.sqlite"),
    )
    # 10:00 on 2024-03-15 in the export's time zone, saved in UTC by SyncEngine
    last_sync = datetime(2024, 3, 15, 17, 0, tzinfo=timezone.utc)
    docs = {doc.doc_type: doc for doc in connector.sync(since=last_sync)}

    assert json.loads(docs["steps"].content)["steps"] == 1734
    assert json.loads(docs["heart_rate"].content)["samples"] == 2
    assert json.loads(docs["active_energy"].content)["kcal"] == 350.0

    # Midnight at the end of that day: nothing of it is read again
    next_day = datetime(2024, 3, 16, 7, 0, tzinfo=timezone.utc)
    assert list(connector.sync(since=next_day)) == []


def test_healthkit_daily_totals_cover_the_day_of_the_last_sync(tmp_path):
    """The HealthKit database is read from the start of that day as well."""
    from ultron.connectors.apple_health import AppleHealthConnector

    db_path = tmp_path / "healthdb.sqlite"
    midnight = datetime(2024, 3, 15, tzinfo=timezone.utc)
    epoch = datetime(2001, 1, 1, tzinfo=timezone.utc)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE samples (data_id, data_type, start_date REAL)")
    conn.execute("CREATE TABLE quantity_samples (data_id, quantity REAL)")
    for data_id, (hours, steps) in enumerate([(-1, 50), (0, 100), (8, 200), (12, 300)]):
        start = midnight + timedelta(hours=hours) - epoch
        conn.execute(
            "INSERT INTO samples VALUES (?, 7, ?)", (data_id, start.total_seconds())
        )
        conn.execute("INSERT INTO quantity_samples VALUES (?, ?)", (data_id, steps))
    conn.commit()
    conn.close()

    connector = AppleHealthConnector(
        export_path=str(tmp_path / "nope.xml"), healthkit_db_path=str(db_path)
    )
    docs = list(connector.sync(since=midnight + timedelta(hours=10)))

    assert [json.loads(doc.content) for doc in docs] == [
        {"date": "2024-03-15", "steps": 600}
    ]


def test_disconnect_is_noop(tmp_path):
    """disconnect() does not raise for a local connector."""
    from ultron.connectors.apple_health import AppleHealthConnector

    connector = AppleHealthConnector(
        export_path=str(tmp_path / "nope.xml"),
        healthkit_db_path=str(tmp_path / "nope.sqlite"),
    )
    connector.disconnect()  # should not raise
