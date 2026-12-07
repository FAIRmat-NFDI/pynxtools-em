# OME-TIFF (OME-XML in the ImageDescription tag)

TIFF files whose ImageDescription holds an OME-XML header, written for example by TRS ImageSP (Troendle CCD cameras on Zeiss EM 900/906/910 TEMs) or by Bio-Formats. The image is written without the data bar that ImageSP appends below it (only `SizeX` x `SizeY` pixels), calibrated with the pixel size of the header.

The metadata of the file are parsed after the ELN. When several files are converted with the same ELN, each NeXus file therefore gets the start time and the sample name of its own image instead of the values set for the whole session.

| Concept | NeXus/HDF5 |
| --------------- | --------------  |
| Image/AcquisitionDate | :heavy_check_mark: `/ENTRY/start_time` and `/ENTRY/measurement/eventID/start_time` |
| Image/Description (specimen) | :heavy_check_mark: `/ENTRY/sampleID/name` |
| Pixels/PhysicalSizeX, PhysicalSizeY (+ units) | :heavy_check_mark: axes of `image_2d` |
| Pixels/SizeX, SizeY | :heavy_check_mark: image without data bar |
| Microscope/Manufacturer (or from the model name), Model | :heavy_check_mark: `/ENTRY/measurement/instrument/fabrication` |
| Detector/Voltage, VoltageUnit (high tension, >= 1 kV) | :heavy_check_mark: `.../electron_source/voltage` |
| Objective/NominalMagnification | :heavy_check_mark: `.../optics/magnification` |
| Experimenter (name or user name) | :heavy_check_mark: additional `/ENTRY/userID` with role operator, unless the ELN lists this person already (same name, or initials such as `ST` of a full name such as `Sara Timm`) |
