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
"""Parser for TIFF images with an OME-XML header in the ImageDescription tag.

Such files are written e.g. by TRS ImageSP (Troendle CCD cameras on Zeiss EM 900 / 906 /
910 TEMs) and by Bio-Formats. The header carries the acquisition date, the specimen
(Image/Description), the microscope, the detector (ImageSP stores the high tension as
detector voltage), the nominal magnification and the pixel size. ImageSP appends a data
bar below the image (operator, date, specimen, magnification, HV, scale bar); only the
SizeX x SizeY pixels of the image itself are written.

The metadata of the file are parsed after the ELN. They therefore replace the values an
ELN sets for all files of a session, which matters when several images of different
specimens or days are converted with the same ELN: each NeXus file gets the start time
and sample name of its own image.
"""

import datetime as dt
import mmap
import re
import xml.etree.ElementTree as ET

import flatdict as fd
import numpy as np
import tifffile
from pynxtools.dataconverter.chunk import prioritized_axes_heuristic
from tzlocal import get_localzone

from pynxtools_em.concepts.mapping_functors_pint import add_specific_metadata_pint
from pynxtools_em.configurations.image_tiff_ome_cfg import (
    OME_DYNAMIC_TO_NEXUS,
    OME_ENTRY_TO_NEXUS,
    OME_STATIC_INSTRUMENT_TO_NEXUS,
)
from pynxtools_em.utils.custom_logging import logger
from pynxtools_em.utils.default_config import (
    DEFAULT_COMPRESSION_LEVEL,
    DEFAULT_VERBOSITY,
    SEPARATOR,
)
from pynxtools_em.utils.get_checksum import get_sha256_of_file_content
from pynxtools_em.utils.pint_custom_unit_registry import ureg
from pynxtools_em.utils.schema_version import EmSchemaVersion

VENDORS = {
    "zeiss": "Zeiss",
    "jeol": "JEOL",
    "fei": "FEI",
    "thermo": "Thermo Fisher",
    "philips": "Philips",
    "hitachi": "Hitachi",
    "tescan": "Tescan",
    "nion": "Nion",
}
VOLT_UNITS = {"v": "V", "kv": "kV", "mv": "MV"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def ome_header(file_path: str) -> str:
    """OME-XML from the ImageDescription tag of the first page ('' if there is none)."""
    try:
        with tifffile.TiffFile(file_path) as tif:
            tag = tif.pages[0].tags.get(270)
            value = tag.value if tag is not None else ""
    except Exception:  # noqa: BLE001
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    value = str(value or "")
    start, end = value.find("<OME"), value.rfind("</OME>")
    if start < 0 or end < 0:
        return ""
    return value[start : end + len("</OME>")]


def vendor_of(text: str) -> str:
    low = str(text or "").lower()
    for key, name in VENDORS.items():
        if low.startswith(key) or f" {key}" in low:
            return name
    return ""


def same_person(operator: str, name: str) -> bool:
    """Is the operator of the file (often only initials, e.g. 'ST') the user ``name``
    given in the ELN (e.g. 'Sara Timm', with ORCID)? Then no second user is added."""
    operator, name = " ".join(operator.split()), " ".join(str(name).split())
    if operator.lower() == name.lower():
        return True
    if re.fullmatch(r"[A-Z]{2,4}", operator) and " " in name:
        if "," in name:  # "Timm, Sara"
            last, first = (part.strip() for part in name.split(",", 1))
            name = f"{first} {last}"
        return "".join(part[0] for part in name.split()).upper() == operator
    return False


class OmeTiffParser:
    def __init__(
        self,
        file_path: str | None = None,
        entry_id: int = 1,
        verbose: bool = DEFAULT_VERBOSITY,
    ):
        self.file_path = file_path or ""
        self.entry_id = max(1, entry_id)
        self.verbose = verbose
        self.id_mgn: dict[str, int] = {"event_id": 1}
        self.metadata = fd.FlatDict({}, "/")
        self.pixels: dict = {}
        self.operator = ""
        self.versions: list[EmSchemaVersion] = [
            EmSchemaVersion("Open Microscopy Environment", "OME-XML", "2016-06")
        ]
        self.supported = False

        if not file_path:
            logger.warning(f"Parser {self.__class__.__name__} needs an OME-TIFF file")
            return

        self.check_if_tiff_ome()

        if not self.supported:
            logger.info(
                f"Parser {self.__class__.__name__} finds no content in {self.file_path} that it supports"
            )

    def check_if_tiff_ome(self):
        """Supported: a TIFF file whose ImageDescription is OME-XML with Image/Pixels."""
        self.supported = False
        try:
            with open(self.file_path, "rb", 0) as file:
                s = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
                magic = s.read(4)
                if magic not in (b"II*\x00", b"MM\x00*"):
                    return
        except (OSError, ValueError):
            return
        xml = ome_header(self.file_path)
        if not xml:
            return
        try:
            root = ET.fromstring(xml)
        except ET.ParseError as exc:
            logger.warning(f"{self.file_path}: OME-XML not readable ({exc})")
            return
        for elem in root.iter():
            elem.tag = _local(elem.tag)
        self.get_metadata(root)
        if self.pixels:
            self.supported = True
        if self.verbose:
            for key, value in self.metadata.items():
                logger.info(f"{key}{SEPARATOR}{type(value)}{SEPARATOR}{value}")

    def get_metadata(self, root: ET.Element):
        """Collect the concepts of the OME header into self.metadata (flat, OME names)."""
        image = root.find("Image")
        pixels = image.find("Pixels") if image is not None else None
        if pixels is None:
            return
        self.pixels = dict(pixels.attrib)
        for name in ("AcquisitionDate", "Description"):
            elem = image.find(name)
            if elem is not None and (elem.text or "").strip():
                self.metadata[f"Image/{name}"] = elem.text.strip()
        if "Image/AcquisitionDate" in self.metadata:
            self.metadata["Image/AcquisitionDate"] = self.iso_with_timezone(
                self.metadata["Image/AcquisitionDate"]
            )
        instrument = root.find("Instrument")
        if instrument is not None:
            microscope = instrument.find("Microscope")
            if microscope is not None:
                model = microscope.get("Model") or ""
                if model:
                    self.metadata["Microscope/Model"] = model
                vendor = microscope.get("Manufacturer") or vendor_of(model)
                if vendor:
                    self.metadata["Microscope/Manufacturer"] = vendor
            objective = instrument.find("Objective")
            if objective is not None and objective.get("NominalMagnification"):
                try:
                    self.metadata["Objective/NominalMagnification"] = float(
                        objective.get("NominalMagnification")
                    )
                except ValueError:
                    pass
            for detector in instrument.findall("Detector"):
                # ImageSP writes the high tension of the microscope as detector voltage
                unit = VOLT_UNITS.get(str(detector.get("VoltageUnit") or "").lower())
                try:
                    value = float(detector.get("Voltage") or "")
                except ValueError:
                    continue
                if unit and ureg.Quantity(value, unit).to(ureg.volt).magnitude >= 1000:
                    self.metadata["HighTension/value"] = value
                    self.metadata["HighTension/unit"] = unit
                    break
        experimenter = root.find("Experimenter")
        if experimenter is not None:
            full = " ".join(
                experimenter.get(k)
                for k in ("FirstName", "MiddleName", "LastName")
                if experimenter.get(k)
            )
            self.operator = full or experimenter.get("UserName") or ""

    @staticmethod
    def iso_with_timezone(value: str) -> str:
        """ISO 8601 with time zone; OME dates without one are local time."""
        try:
            date = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
        if date.tzinfo is None:
            try:
                date = date.replace(tzinfo=get_localzone())
            except Exception:  # noqa: BLE001
                date = date.astimezone()
        return date.isoformat()

    def parse(self, template: dict) -> dict:
        """Perform actual parsing."""
        if self.supported:
            with open(self.file_path, "rb", 0) as fp:
                self.file_path_sha256 = get_sha256_of_file_content(fp)
            logger.info(
                f"Parsing {self.file_path} OME-TIFF with SHA256 {self.file_path_sha256} ..."
            )
            self.process_event_data_em_metadata(template)
            self.process_event_data_em_data(template)
        return template

    def process_event_data_em_metadata(self, template: dict) -> dict:
        """Map the OME metadata; values of the file replace those of the ELN."""
        for cfg in (OME_ENTRY_TO_NEXUS, OME_STATIC_INSTRUMENT_TO_NEXUS):
            add_specific_metadata_pint(cfg, self.metadata, [self.entry_id], template)
        add_specific_metadata_pint(
            OME_DYNAMIC_TO_NEXUS,
            self.metadata,
            [self.entry_id, self.id_mgn["event_id"]],
            template,
        )
        if self.operator:  # the operator as an additional user, unless already listed
            prefix = f"/ENTRY[entry{self.entry_id}]/userID[user"
            names = [
                str(v)
                for k, v in template.items()
                if k.startswith(prefix) and k.endswith("]/name")
            ]
            if not any(same_person(self.operator, name) for name in names):
                used = {
                    k[len(prefix) :].split("]", 1)[0]
                    for k in template.keys()
                    if k.startswith(prefix)
                }
                idx = 1
                while str(idx) in used:
                    idx += 1
                template[f"{prefix}{idx}]/name"] = self.operator
                template[f"{prefix}{idx}]/role"] = "operator"
        return template

    def process_event_data_em_data(self, template: dict) -> dict:
        """Write the image (without data bar), calibrated with the pixel size of the header."""
        with tifffile.TiffFile(self.file_path) as tif:
            page = tif.pages[0]
            try:
                numpy_array = page.asarray()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"{self.file_path}: image not readable ({exc})")
                return template
        if numpy_array.ndim == 3 and numpy_array.shape[-1] in (3, 4):
            numpy_array = numpy_array[..., :3].mean(axis=-1).astype(np.float32)
        if numpy_array.ndim != 2:
            logger.warning(f"{self.file_path}: {numpy_array.ndim}D data not supported")
            return template
        try:
            nx = int(self.pixels.get("SizeX", 0))
            ny = int(self.pixels.get("SizeY", 0))
        except ValueError:
            nx = ny = 0
        if 0 < ny <= numpy_array.shape[0] and 0 < nx <= numpy_array.shape[1]:
            numpy_array = numpy_array[:ny, :nx]  # without the data bar of ImageSP
        numpy_array = np.flipud(numpy_array)

        trg = (
            f"/ENTRY[entry{self.entry_id}]/measurement/eventID[event"
            f"{self.id_mgn['event_id']}]/imageID[image1]/image_2d"
        )
        template[f"{trg}/title"] = str(self.metadata.get("Image/Description", "Image"))
        template[f"{trg}/@signal"] = "real"
        dims = ["i", "j"]  # i == x (fastest), j == y
        for idx, dim in enumerate(dims):
            template[f"{trg}/@AXISNAME_indices[axis_{dim}_indices]"] = np.uint32(idx)
        template[f"{trg}/@axes"] = [f"axis_{dim}" for dim in dims[::-1]]
        template[f"{trg}/real"] = {
            "compress": numpy_array,
            "strength": DEFAULT_COMPRESSION_LEVEL,
            "chunks": prioritized_axes_heuristic(
                numpy_array, np.arange(numpy_array.ndim)
            ),
        }
        template[f"{trg}/real/@long_name"] = "Real part of the image intensity"

        sxy = {"i": ureg.Quantity(1.0), "j": ureg.Quantity(1.0)}
        for dim, axis in (("i", "X"), ("j", "Y")):
            try:
                size = float(self.pixels.get(f"PhysicalSize{axis}", ""))
            except ValueError:
                continue
            unit = self.pixels.get(f"PhysicalSize{axis}Unit") or "µm"
            try:
                sxy[dim] = ureg.Quantity(size, unit.replace("µ", "u"))
            except Exception:  # noqa: BLE001
                logger.warning(f"Unknown unit {unit} of PhysicalSize{axis}")
        nxy = {"i": np.shape(numpy_array)[1], "j": np.shape(numpy_array)[0]}
        for dim in dims:
            axis = np.asarray(
                np.linspace(0, nxy[dim] - 1, num=nxy[dim], endpoint=True)
                * sxy[dim].magnitude,
                dtype=np.float32,
            )
            template[f"{trg}/AXISNAME[axis_{dim}]"] = {
                "compress": axis,
                "strength": DEFAULT_COMPRESSION_LEVEL,
                "chunks": prioritized_axes_heuristic(axis, np.arange(axis.ndim)),
            }
            template[f"{trg}/AXISNAME[axis_{dim}]/@long_name"] = (
                f"Coordinate along {dim}-axis ({sxy[dim].units if not sxy[dim].dimensionless else 'pixel'})"
            )
            if not sxy[dim].dimensionless:
                template[f"{trg}/AXISNAME[axis_{dim}]/@units"] = f"{sxy[dim].units}"
        return template
