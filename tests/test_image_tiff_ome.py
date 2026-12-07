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
"""OME-TIFF (as written by TRS ImageSP on a Zeiss EM 906): metadata of each file replace
those of the ELN, calibration, data bar removed."""

import h5py
import numpy as np
import pytest
import yaml
from pynxtools.dataconverter.convert import convert

from pynxtools_em.parsers.image_tiff_jeol import JeolTiffParser
from pynxtools_em.parsers.image_tiff_ome import OmeTiffParser, same_person

tifffile = pytest.importorskip("tifffile")

OME_XML = """<?xml version="1.0" encoding="UTF-8"?>
<OME xmlns="http://www.openmicroscopy.org/Schemas/OME/2016-06" Creator="" UUID="urn:uuid:0">
 <Experimenter xmlns="" ID="Experimenter:001" UserName="ST"/>
 <Instrument xmlns="" ID="Instrument:01"><Microscope Type="Other" Model="ZEISS906"/>
  <Detector ID="Detector:01" Type="CCD" Manufacturer="Troendle Restlicht Verstaerkersysteme"
   Model="TRS USB (2048x2048)" Voltage="80" VoltageUnit="kV"/>
  <Objective ID="Objective:01" NominalMagnification="10000"/></Instrument>
 <Image xmlns="" ID="Image:001" Name="image02">
  <Pixels ID="Pixels:01" DimensionOrder="XYZCT" SizeC="1" SizeT="1" SizeX="64" SizeY="48"
   SizeZ="1" PhysicalSizeX="4.18787294620415" PhysicalSizeXUnit="nm"
   PhysicalSizeY="4.18787294620415" PhysicalSizeYUnit="nm" Type="uint8"/>
  <AcquisitionDate>{date}</AcquisitionDate><Description>{specimen}</Description></Image>
</OME>"""

ELN = {
    "entry": {"experiment_alias": "session", "start_time": "2026-11-01T08:00:00+01:00"},
    "sample": {"name": "all specimens", "is_simulation": False, "atom_types": "Os"},
    "user": [{"name": "Jane Doe"}],
}


def write_ome_tiff(path, date, specimen):
    data = np.arange(53 * 64, dtype=np.uint32).reshape(53, 64).astype(np.uint8)
    data[48:] = 255  # data bar below the image, as written by ImageSP
    tifffile.imwrite(
        path,
        data,
        description=OME_XML.format(date=date, specimen=specimen),
        metadata=None,
        software="ImageSP",
    )
    return str(path)


def test_ome_tiff_metadata_replace_eln(tmp_path):
    eln = tmp_path / "eln_data.yaml"
    eln.write_text(yaml.safe_dump(ELN))
    files = [
        write_ome_tiff(tmp_path / "a.tif", "2026-11-06T12:05:27+01:00", "Os80_IIb"),
        write_ome_tiff(tmp_path / "b.tif", "2026-11-07T09:30:00+01:00", "Os81_Ia"),
    ]
    got = []
    for k, tif in enumerate(files):
        assert OmeTiffParser(tif).supported
        assert not JeolTiffParser([tif]).supported
        out = tmp_path / f"{k}.nxs"
        convert(input_file=(tif, str(eln)), reader="em", nxdl="NXem", output=str(out))
        with h5py.File(out, "r") as h5:
            entry = h5["entry1"]
            img = entry["measurement/event1/image1/image_2d"]
            assert img["real"].shape == (48, 64)  # without data bar
            assert img["axis_i"].attrs["units"] == "nanometer"
            assert abs(img["axis_i"][1] - 4.18787) < 1e-4
            event = entry["measurement/event1"]
            assert event["instrument/optics/magnification"][()] == 10000
            volt = event["instrument/ebeam_column/electron_source/voltage"]
            assert volt[()] == 80000 and volt.attrs["units"] == "volt"
            fab = entry["measurement/instrument/fabrication"]
            assert fab["model"][()] == b"ZEISS906" and fab["vendor"][()] == b"Zeiss"
            users = {
                entry[u]["name"][()].decode() for u in entry if u.startswith("user")
            }
            assert users == {"Jane Doe", "ST"}
            got.append(
                (entry["start_time"][()].decode(), entry["sample/name"][()].decode())
            )
    assert got == [
        ("2026-11-06T12:05:27+01:00", "Os80_IIb"),
        ("2026-11-07T09:30:00+01:00", "Os81_Ia"),
    ]


def test_plain_tiff_is_not_ome(tmp_path):
    path = tmp_path / "plain.tif"
    tifffile.imwrite(path, np.zeros((8, 8), np.uint8), description="just a description")
    assert not OmeTiffParser(str(path)).supported


def test_operator_given_in_full_in_the_eln(tmp_path):
    """The operator 'ST' of the file is 'Sara Timm' (with ORCID) of the ELN: one user."""
    assert same_person("ST", "Sara Timm") and same_person("ST", "Timm, Sara")
    assert not same_person("ST", "Stefan Meier") and not same_person("st", "Sara Timm")
    eln = tmp_path / "eln_data.yaml"
    eln.write_text(
        yaml.safe_dump(
            dict(ELN, user=[{"name": "Sara Timm", "orcid": "0000-0002-1825-0097"}])
        )
    )
    tif = write_ome_tiff(tmp_path / "a.tif", "2026-11-06T12:05:27+01:00", "Os80_IIb")
    out = tmp_path / "a.nxs"
    convert(input_file=(tif, str(eln)), reader="em", nxdl="NXem", output=str(out))
    with h5py.File(out, "r") as h5:
        users = [k for k in h5["entry1"] if k.startswith("user")]
        assert users == ["user1"]
        assert h5["entry1/user1/name"][()] == b"Sara Timm"
