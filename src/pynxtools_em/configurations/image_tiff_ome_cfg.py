#
# Copyright The NOMAD Authors.
#
# This file is part of NOMAD. See https://nomad-lab.eu for further info.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
"""Configuration of the OME-TIFF image parser (OME-XML in the ImageDescription tag)."""

from typing import Any

from pynxtools_em.utils.pint_custom_unit_registry import ureg

# metadata of the file itself; these are parsed after the ELN and therefore replace
# values that an ELN sets for all files of a session (start time, sample name)
OME_ENTRY_TO_NEXUS: dict[str, Any] = {
    "prefix_trg": "/ENTRY[entry*]",
    "prefix_src": "",
    "map_to_str": [
        ("start_time", "Image/AcquisitionDate"),
        ("sampleID[sample]/name", "Image/Description"),
    ],
}

OME_STATIC_INSTRUMENT_TO_NEXUS: dict[str, Any] = {
    "prefix_trg": "/ENTRY[entry*]/measurement/instrument",
    "prefix_src": "",
    "map_to_str": [
        ("fabrication/vendor", "Microscope/Manufacturer"),
        ("fabrication/model", "Microscope/Model"),
    ],
}

OME_DYNAMIC_TO_NEXUS: dict[str, Any] = {
    "prefix_trg": "/ENTRY[entry*]/measurement/eventID[event*]",
    "prefix_src": "",
    "map_to_str": [("start_time", "Image/AcquisitionDate")],
    "map_to_f8": [
        (
            "instrument/optics/magnification",
            ureg.nx_dimensionless,
            "Objective/NominalMagnification",
        ),
        (
            "instrument/ebeam_column/electron_source/voltage",
            ureg.volt,
            "HighTension/value",
            "HighTension/unit",
        ),
    ],
}
