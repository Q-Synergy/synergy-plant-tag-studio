# Synergy Plant Tag Studio

**Current release: 1.4.6**

Synergy Plant Tag Studio is a Windows desktop application for preparing,
previewing, and printing plant tags. The first public release is 1.4.6.
Download the Windows executable from the GitHub Releases page.

This Windows tool is designed only for the CAB MACH1/300 with 25 mm x 180 mm
Dura Tag self-tie plant tags. It sends raw EZPL print instructions and does
not use cablabel or the Windows driver's stock/margin conversion. The app
cannot verify the physical printer model or loaded stock; another setup may
produce incorrect output or unexpected printer behavior. Do not send jobs to
another printer or use different stock.

## Start

Download and run the Windows executable attached to the GitHub release. In a
source or build folder, double-click `Synergy Plant Tag Studio.exe` or run
`Run App.cmd`.

1. Open **Output settings…** beside the preview. Choose `CAB MACH1/300` or
   **Save as PRN print file**. The selected destination and printer status stay
   visible in the preview footer.
2. In **Prepare labels**, select **Plant tags** to create a sequence, or select
   **Import CSV…** in the upper right to open a farm-app export.
3. Check the live layout. Tags are packed four per physical row in entry or
   file order.
4. Once label data is ready, use **Print labels** or **Save print file…** in
   the preview footer.

Only Windows printer queues whose names match CAB MACH1/300 are shown, and
the queue connection is checked again immediately before RAW data is submitted.
These checks do not identify the physical printer or verify the loaded stock.
Confirm that the connected device is a CAB MACH1/300 and that it is loaded with
25 mm x 180 mm Dura Tag self-tie plant tags before printing. When the printer
is unavailable, the PRN-file option remains usable; a PRN file still contains
printer-specific instructions and must only be sent to the supported setup.

## Rebuild from source

On Windows, run `Build App.cmd`. It uses Python 3.12 and the pinned packages
in `requirements-build.txt`; if a package is missing, it prints the install
command. The build produces `Synergy Plant Tag Studio.exe` in this folder.

## License

No license is provided. Public visibility does not grant permission to reuse,
modify, or redistribute this source. Confirm rights and permissions with
Synergy Wellness before reusing it.

### Printer settings

In **Output settings**, **Use printer settings for speed, darkness and
tear-off** starts on. The switch uses the values currently active on the CAB.
The selection applies to both direct printing and saved PRN files. The printer may still
be using values from an earlier job. Use **Get** in cab's MACH1/2-Load
utility to review the printer's configuration before using this option.

Turn the switch off for the Studio defaults of 3 inches per second,
darkness 10 and a 13 mm tear-off setting. Both options send the plant-tag
dimensions, black-mark registration, alignment and thermal-transfer mode.

### Create sequence

Enter a batch code, cultivar, starting plant number and quantity. For example,
batch `PER-2026-W10-001`, start `79`, and quantity `3` generates:

- `SF-PLANT-PER-2026-W10-001-079`
- `SF-PLANT-PER-2026-W10-001-080`
- `SF-PLANT-PER-2026-W10-001-081`

Batch codes are converted to uppercase. Starting plant number and quantity
must each be between 1 and 999.

Continue in the empty row below to add another batch or cultivar.

### Import CSV

Select **Import CSV…** from either label view and choose a UTF-8,
comma-separated file. The picker starts in Downloads and remembers the folder
from the last file you selected, including after an app restart. The app checks
the headers to identify the label type
and shows the detected type in the review window. Confirming puts the data
in the matching view. Plant tags use these headers:

```text
tag,cultivar,batch_code
```

Bucket tags have a separate workspace. Their CSV format, preview and output
are pending confirmation of the fields and physical label design.

Each row of the plant CSV becomes one label, in the supplied order. `tag` is printed as the
large text and encoded in the QR; `cultivar` is printed as supplied;
`batch_code` appears in the import table for reference. Cultivar names such as
`Banana Shack #4` are supported. See `Sample Plant Tags.csv` for an example.

The farm app owns the plant data. This tool only checks that the required
columns exist, the cultivar is present, and the Tag ID fits the 30-character
print/QR format. It does not infer, renumber, sort, or deduplicate CSV rows.

Physical rows are sent one at a time. The progress area shows both rows and
actual tags, and **Cancel remaining** stops rows that have not yet been sent.
The current physical row cannot be recalled once it reaches the Windows print
queue.

The QR payload is exactly the upper-case Tag ID shown on the tag. Tag IDs may contain QR
alphanumeric characters and must be no longer than the 30-character maximum.
The app prints a fixed QR Version 2 with M error correction and 9-dot modules.
The 25 x 25 matrix is approximately 19.1 mm square. It is centred on each
25 mm tag, leaving approximately 3 mm of clear label around it.

For the phone check, read a printed QR and confirm the displayed text exactly
matches the printed Tag ID. A bare Tag ID displays as text and does not open the
farm app. For the farm-app check, place the cursor in the app's scan field and
use the handheld barcode scanner. The scanner types the Tag ID and the matching
plant record should open.

The print geometry is specific to the supported CAB MACH1/300 and Dura Tag
25 mm x 180 mm self-tie plant-tag stock. It is based on the successful
physical alignment tests:

- Nominal tag stock size: 25 x 180 mm; calibrated tag body length and pitch: 176 mm and 179 mm
- Four tags across: 25 × 176 mm each on a 100 mm web
- Logical print width: 110 mm
- Horizontal stock origin: +2.54 mm
- Label pitch / black mark: 179 mm / 4 mm
- Studio default tear-off stop position: 13 mm
- Printed content: bottom 90 mm only
- QR matrix: approximately 19.1 mm square, with approximately 3 mm clear space around it
- Studio default print speed: 3 inches per second
