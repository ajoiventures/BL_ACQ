"""Read the pinned Seminole 2026 final assessment roll for research screening."""
import csv
import hashlib
import io
import json
import re
from pathlib import Path
from zipfile import ZipFile

from .acquisition_source_gate import Purpose, route

SOURCE = "seminole_2026_final_roll"
ARCHIVE_SHA = "eeb561e484a25f63fb9fbe065919bc2ff927f024341e86b028f493ffbcddbefa"
MEMBER = "NAL69F202601.csv"
SCHEMA_SHA = "bcc23e100fa8a3e8f645b25df97bd337684512266115770495d3c283143cbd57"
SOURCE_URL = ("https://floridarevenue.com/property/dataportal/Documents/PTO%20Data%20Portal/"
              "Tax%20Roll%20Data%20Files/NAL/2026F/Seminole%2069%20Final%20NAL%202026.zip")


def load(path):
    gate = route("FDOR", Purpose.COMMERCIAL_RESEARCH)
    if gate["disposition"] != "HOLD" or gate["data_release_authorized"]:
        raise ValueError("Unexpected disposition for the Seminole research archive")
    with Path(path).open("rb") as stream:
        raw = stream.read(14_168_640)
    if len(raw) != 14_168_639 or hashlib.sha256(raw).hexdigest() != ARCHIVE_SHA:
        raise ValueError("Seminole roll archive size or digest mismatch")
    seen = set()
    records = []
    with ZipFile(io.BytesIO(raw)) as archive:
        info = archive.getinfo(MEMBER)
        if info.file_size != 91_707_556 or info.CRC != 0xca835a56:
            raise ValueError("Seminole roll member mismatch")
        with archive.open(info) as member, io.TextIOWrapper(member, encoding="cp1252", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            required = {"CO_NO", "ASMNT_YR", "FILE_T", "PARCEL_ID", "NO_RES_UNTS", "NO_BULDNG", "DOR_UC"}
            fields = reader.fieldnames or []
            if (not required.issubset(fields) or len(set(fields)) != len(fields)
                    or hashlib.sha256(json.dumps(fields).encode()).hexdigest() != SCHEMA_SHA):
                raise ValueError("Unexpected Seminole roll layout")
            for row in reader:
                identity = row["PARCEL_ID"].strip()
                if (len(seen) >= 179_757 or None in row or None in row.values()
                        or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", identity) or identity in seen
                        or (row["CO_NO"], row["ASMNT_YR"], row["FILE_T"]) != ("69", "2026", "R")):
                    raise ValueError("Invalid Seminole roll identity or scope")
                seen.add(identity)
                units = row["NO_RES_UNTS"].strip()
                if units not in {"2", "3", "4"}:
                    continue
                buildings = row["NO_BULDNG"].strip()
                code = row["DOR_UC"].strip()
                if ((buildings and not re.fullmatch(r"[0-9]{1,5}", buildings))
                        or (code and not re.fullmatch(r"[0-9]{1,4}", code))):
                    raise ValueError("Invalid Seminole reported attributes")
                records.append({"parcel_key": "12117:" + identity,
                                "reported_units": int(units),
                                "reported_buildings": int(buildings) if buildings else None,
                                "source_observations": [{"feature_id": identity, "city": "", "use_code": code}]})
    if len(seen) != 179_757 or len(records) != 1_706:
        raise ValueError("Seminole roll counts differ from pinned coverage")
    return sorted(records, key=lambda row: row["parcel_key"]), {
        "snapshot_source": SOURCE, "source_url": SOURCE_URL, "archive_sha256": ARCHIVE_SHA,
        "member": MEMBER, "schema_sha256": SCHEMA_SHA, "county_fips": "12117", "inventory_count": len(seen),
        "source_gate": gate, "authority": "RESEARCH_ONLY",
        "legal_unit_basis": "UNKNOWN", "research_quarantine_required": True,
    }
