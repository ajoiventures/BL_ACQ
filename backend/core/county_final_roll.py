"""Read pinned 2026 county final assessment rolls for research screening."""
import csv
import hashlib
import io
import json
import re
from pathlib import Path
from dataclasses import dataclass
from copy import deepcopy
from zipfile import ZipFile

from .acquisition_source_gate import Purpose, route

SCHEMA_SHA = "bcc23e100fa8a3e8f645b25df97bd337684512266115770495d3c283143cbd57"
DIRECTORY = ("https://floridarevenue.com/property/dataportal/Documents/PTO%20Data%20Portal/"
             "Tax%20Roll%20Data%20Files/NAL/2026F/")


@dataclass(frozen=True)
class Roll:
    county: str
    dor_code: str
    fips: str
    sha256: str
    archive_bytes: int
    member_bytes: int
    crc: int
    inventory: int
    targets: int

    @property
    def member(self):
        return f"NAL{self.dor_code}F202601.csv"


ROLLS = {
    "seminole_2026_final_roll": Roll('Seminole', '69', '12117', 'eeb561e484a25f63fb9fbe065919bc2ff927f024341e86b028f493ffbcddbefa', 14168639, 91707556, 3397605974, 179757, 1706),
    "osceola_2026_final_roll": Roll('Osceola', '59', '12097', 'cdaada3dfc58e0d86865267085aa29301c9abb7e9b4aac16c1a783bb48935341', 14082978, 112493378, 2924691582, 215895, 1924),
    "lake_2026_final_roll": Roll('Lake', '45', '12069', 'e2d9969fc72488b9ca2d325173489b331d2c93b8296ce02caeb8eea7051f793e', 18416520, 115335590, 4023298115, 215805, 2593),
    "volusia_2026_final_roll": Roll('Volusia', '74', '12127', '018f04357f094b46004f0baed66d82b8c8be7a76ba51de50b4812d394056d99d', 24173778, 161647587, 4066279605, 312278, 4348),
}


# At most one projected cohort per allowlisted archive. Original bytes are not retained.
_verified_projections = {}


def parse_projection(raw, roll):
    seen = set()
    records = []
    with ZipFile(io.BytesIO(raw)) as archive:
        info = archive.getinfo(roll.member)
        if info.file_size != roll.member_bytes or info.CRC != roll.crc:
            raise ValueError("county roll member mismatch")
        with archive.open(info) as member, io.TextIOWrapper(member, encoding="cp1252", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            required = {"CO_NO", "ASMNT_YR", "FILE_T", "PARCEL_ID", "NO_RES_UNTS", "NO_BULDNG", "DOR_UC"}
            fields = reader.fieldnames or []
            if (not required.issubset(fields) or len(set(fields)) != len(fields)
                    or hashlib.sha256(json.dumps(fields).encode()).hexdigest() != SCHEMA_SHA):
                raise ValueError("Unexpected county roll layout")
            for row in reader:
                identity = row["PARCEL_ID"].strip()
                if (len(seen) >= roll.inventory or None in row or None in row.values()
                        or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", identity) or identity in seen
                        or (row["CO_NO"], row["ASMNT_YR"], row["FILE_T"]) != (roll.dor_code, "2026", "R")):
                    raise ValueError("Invalid county roll identity or scope")
                seen.add(identity)
                units = row["NO_RES_UNTS"].strip()
                if units not in {"2", "3", "4"}:
                    continue
                buildings = row["NO_BULDNG"].strip()
                code = row["DOR_UC"].strip()
                if ((buildings and not re.fullmatch(r"[0-9]{1,5}", buildings))
                        or (code and not re.fullmatch(r"[0-9]{1,4}", code))):
                    raise ValueError("Invalid county reported attributes")
                records.append({"parcel_key": roll.fips + ":" + identity,
                                "reported_units": int(units),
                                "reported_buildings": int(buildings) if buildings else None,
                                "source_observations": [{"feature_id": identity, "city": "", "use_code": code}]})
    if len(seen) != roll.inventory or len(records) != roll.targets:
        raise ValueError("county roll counts differ from pinned coverage")
    records.sort(key=lambda row: row["parcel_key"])
    return records


def load(path, source):
    roll = ROLLS[source]
    gate = route("FDOR", Purpose.COMMERCIAL_RESEARCH)
    if gate["disposition"] != "HOLD" or gate["data_release_authorized"]:
        raise ValueError("Unexpected disposition for the county research archive")
    with Path(path).open("rb") as stream:
        raw = stream.read(roll.archive_bytes + 1)
    if len(raw) != roll.archive_bytes or hashlib.sha256(raw).hexdigest() != roll.sha256:
        raise ValueError("county roll archive size or digest mismatch")
    if roll not in _verified_projections:
        _verified_projections[roll] = parse_projection(raw, roll)
    records = deepcopy(_verified_projections[roll])
    return records, {
        "snapshot_source": source, "source_url": DIRECTORY + f"{roll.county}%20{roll.dor_code}%20Final%20NAL%202026.zip", "archive_sha256": roll.sha256,
        "member": roll.member, "schema_sha256": SCHEMA_SHA, "county_fips": roll.fips, "inventory_count": roll.inventory,
        "source_gate": gate, "authority": "RESEARCH_ONLY",
        "legal_unit_basis": "UNKNOWN", "research_quarantine_required": True,
    }
