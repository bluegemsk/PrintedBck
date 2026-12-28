# Print media evaluation: transparent film vs archival paper

This note summarises our evaluation of transparent materials (PET/Mylar laser film,
cellulose acetate, inkjet/OHP transparencies) compared with archival paper and opaque
synthetic paper for PrintedBck sheets. Retail prices were checked in December 2026.
The conclusions are unchanged for v0.1.3; see the media summary in the [README](../README.md#printing-scanning-and-media).

## Conclusion

On common office laser printers and **reflective** flatbed scanners, laser-rated PET
transparency film does **not** raise the recoverable density above good matte archival
paper (ISO 9706). It adds feeding, sensing, glare, toner-adhesion and abrasion risks and
costs about 5-10x more per sheet.

* **Default:** matte archival ISO 9706 laser paper.
* **Waterproof / tear-resistant backups:** an opaque white synthetic sheet rated for laser
  printers (Teslin, Xerox NeverTear, or a laser-rated polyester synthetic paper), not clear film.
* **Clear PET film:** only worth testing with a scanner that has a transparency unit
  (backlight), or if sheets must be read by transmitted light.

## 1. Optical and scanning properties

* Office flatbeds and MFPs scan by **reflection**: the light is under the glass and the lid is
  a white or dark reflector. Film is meant to be scanned with light passing through it,
  which needs a transparency unit or backlit lid
  ([Canada.ca](https://www.canada.ca/en/heritage-information-network/services/digitization/how-to-scan-transparencies-and-negatives.html),
  [PetaPixel](https://petapixel.com/2011/07/14/how-to-scan-film-using-your-ordinary-flatbed-scanner/)).
* Scanning clear film reflectively over a white backing makes the light cross the film twice.
  Any air gap between film, glass and backing adds a faint offset shadow at edges (parallax).
  The offset is on the order of the film thickness, about 100 µm, which is **about 2.4 pixels
  at 600 DPI** (one pixel is about 42 µm). That matters for 3-4 pixel modules. Glossy PET also
  gives specular glare, reflections between glass and film, and Newton's rings where two smooth
  surfaces touch. These are physical effects; we found no published measurement of them for
  data sheets.
* Matte or frosted polyester cuts glare but scatters light, which lowers edge sharpness and
  contrast for small modules, so it does not clearly beat matte paper.
* Contrast: a binary decoder only needs black and white to separate cleanly. On matte paper,
  fused black toner typically reaches a reflection density of about 1.3-1.6 (roughly 25-40:1
  against paper white). Laser toner on film is often **not fully opaque**: suppliers of laser film
  for screen-printing positives say laser printing reaches a lower maximum density than
  imagesetters and sell "toner densifier" sprays
  ([Rittagraf](https://www.rittagraf.com/en/matte-laser-film-film-positives-a4-a3-sheet.html));
  screen-printing guidance puts usable film-positive density at about 3.5-4+ in transmission
  ([Daxshow](https://daxshow.com/page/screen-printing-film-positives/)). In a reflective scan
  with a white backing, pinholes or thin toner let light through, bounce off the backing and
  come back, so black modules read as grey. On opaque paper this hurts less. We found no
  published head-to-head Dmax/Dmin figures; this should be measured on the actual devices.

## 2. Printability and achievable density

* **Heat:** laser-rated transparency film is heat-stabilised biaxially oriented PET (BOPET),
  typically about 100 µm, coated for toner adhesion and antistatic
  ([Bleher](https://www.bleher.com/en/transparencies/)). Cellulose acetate softens at about
  60-97 °C ([LookChem](https://www.lookchem.com/Dictionary/Cellulose-Acetate/)); a laser fuser
  runs far hotter, so acetate and inkjet film can melt or warp in a laser printer and damage it
  ([Dark Skies Film](https://darkskiesfilm.com/what-material-is-transparency-film-for-laser-printers-acetate/),
  [Castle Ink](https://castleink.com/blogs/printer-help/how-to-print-on-transparency-paper)).
* Even laser PET wrinkles or curls on the "Plain paper" setting. The "Transparency" media type
  lowers fuser heat and slows the engine, and transparencies are simplex only
  ([Whizz-Tech](https://whizz-tech.com/support/printers/transparencies-wrinkle-supported-media-duplex-restrictions/)).
  A cooler fuser can mean weaker toner fusing.
* **Toner adhesion:** polyester compresses less than paper in the fuser, so toner can be
  under-fused, leaving voids, smearing or flaking
  ([Ripped Sheets](https://rippedsheets.com/technical-support/toner-flaking-off-incomplete-print-polyester-tags.html)).
  Toner sits on the smooth plastic instead of anchoring into fibres and is more exposed to scratching.
* **Inkjet film** dries slowly, smears, is often unsupported by printers, and dye inks are
  water-sensitive and less lightfast: a poor choice for archival binary data.
* **Density:** on office gear the limit is the printer's and scanner's modulation transfer,
  toner scatter and registration, not the substrate. A smooth film avoids paper-fibre texture
  (mentioned by the [PaperBack write-up](https://3.14.by/en/read/paperback-paper-backup-timecapsule))
  - a small advantage outweighed by glare, double-pass shadows, pinholes and feeding variation.
  **Keep the 150-300 KB per A4 side target** and treat film as an experiment, not an upgrade.
  This range matches the PrintedBck profiles `reliable` (153,714 B per A4 side) and
  `high-density` (273,581 B per A4 side) at 600 DPI with the default 25 % Reed-Solomon parity.

## 3. Durability and archival longevity

* Polyester (PET/Mylar) is chemically inert and tear-resistant and "may last over 500 years"
  ([University of Illinois PSAP](https://psap.library.illinois.edu/collection-id-guide/plastictransparencies));
  NEDCC calls it the most stable film base ([NEDCC](https://www.nedcc.org/preservation101/session-5/5film-supports)).
* Cellulose acetate suffers from **vinegar syndrome**: it gives off acetic acid, shrinks, becomes
  brittle and can spread the decay to nearby acetate.
* ISO 9706 / ANSI Z39.48 archival paper is designed to last several hundred years; alkaline paper is
  cited at about 500 years for average grades and over 1,000 for the best
  ([ISO 9706](https://en.wikipedia.org/wiki/ISO_9706)). Paper is vulnerable to water, fire and tearing;
  PET wins on water and tearing, but the weak point of a printed sheet is the toner image, not the base.
* Toner on PET is more exposed to abrasion; store sheets in archival polyester sleeves or interleave
  them with unbuffered paper. Lamination adds glare and its own ageing risks - not recommended for
  the printed face.
* **Handling:** PET builds up static (multi-feeds), and printers with optical media sensors may not
  detect clear film without a paper sensor strip or white edge tape
  ([Bleher](https://www.bleher.com/en/transparencies/), [HP](https://support.hp.com/za-en/document/bpp02145)).

## 4. Cost (retail, December 2026)

| Medium | Price | Per sheet |
|---|---|---|
| Laser PET transparency film, A4 | £6 / 10, £12 / 25, £20 / 50 ([source](https://cyanotype.co.uk/product/a4-laser-transparency-film)) | ~£0.40-0.60 |
| ISO 9706 acid-free paper, A4, 90-100 gsm | £7.95-10.95 / 100, £20.95-27.95 / 500 ([source](https://www.my-history.co.uk/acatalog/A4-Acid-free-Paper-ISO-9706-AQP.html)) | ~£0.04-0.11 |
| Teslin synthetic paper, A4 | e.g. $100 / 40 sheets on Amazon (poor retail price; bulk packs exist) ([source](https://www.amazon.com/Teslin-Paper-Printing-Teslin_A4_40-Sheets/dp/B09VTKX55S)) | ~$2.50 retail |

## 5. Recommendation for PrintedBck

1. **Default:** matte archival ISO 9706 laser paper, about 90-120 gsm, laser printer at 600 DPI,
   reflective scan at 600 DPI or more saved as TIFF or PNG.
2. **Waterproof / tear-resistant:** opaque white laser-rated synthetic paper such as
   [Teslin](https://en.wikipedia.org/wiki/Teslin_(material)) or Xerox NeverTear. It scans like paper,
   so the decoder needs no changes. Check the grade is rated for laser printers (Yupo is
   polypropylene-based - check laser compatibility of the specific grade).
3. **Clear laser PET film** only with a transparency-unit scanner or as a deliberate experiment:
   laser-rated BOPET (never acetate or inkjet film), sensor-strip film if the printer needs it,
   "Transparency" media type, simplex, bypass tray; printed side against the glass, flat white backing
   with no gap, sleeves for storage. Expect no density gain and validate with real print-scan round trips.
4. **Avoid** cellulose acetate (melts/warps in laser printers, vinegar syndrome) and inkjet
   transparency film for archival data.
