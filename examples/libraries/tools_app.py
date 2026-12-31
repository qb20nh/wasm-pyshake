"""Versions, dates and domain names, with packaging, attrs, python-dateutil and idna."""

import json

import attrs
import idna
from dateutil import parser
from dateutil.relativedelta import relativedelta
from hypothesis import strategies as st
from packaging.requirements import Requirement
from packaging.version import InvalidVersion, Version

from wasm_pyshake import entry


@attrs.define(order=True)
class Release:
    version: Version = attrs.field(converter=Version)
    day: str = attrs.field(validator=attrs.validators.instance_of(str))


VERSIONS = st.builds("{}.{}{}".format, st.integers(0, 3), st.integers(0, 20), st.sampled_from(["", ".1", "rc1", ".dev3", "+local", "?"]))
DAYS = st.sampled_from(["2025-01-31", "31 Jan 2025 10:20", "Feb 29, 2024", "2024-12-25T10:00:00Z", "10/11/12"])


@entry(
    releases=st.lists(st.tuples(VERSIONS, DAYS), max_size=6),
    wanted=st.sampled_from(["pkg>=1.2,<3", "pkg[extra]~=2.1; python_version > '3.8'", "pkg!=1.0"]),
    domain=st.sampled_from(["example.com", "bücher.example", "한국.kr", "a..b"]),
    months=st.integers(-20, 20),
)
def summary(releases, wanted, domain, months):
    found, bad = [], []
    for version, day in releases:
        try:
            found.append(Release(version, (parser.parse(day) + relativedelta(months=months)).isoformat()))
        except InvalidVersion as error:
            bad.append(str(error))
    requirement = Requirement(wanted)
    try:
        name = idna.encode(domain).decode()
    except idna.IDNAError as error:
        name = str(error)
    return json.dumps({
        "sorted": [attrs.asdict(release, value_serializer=lambda *item: str(item[2])) for release in sorted(found)],
        "fits": [str(r.version) for r in found if r.version in requirement.specifier],
        "requirement": str(requirement), "bad": bad, "domain": name,
    })  # fmt: skip
