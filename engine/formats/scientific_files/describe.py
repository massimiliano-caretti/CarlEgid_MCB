"""
One entry point per use of the scientific readers:

  describe(path, settings, outputs)   the full description for inspect_file / summarize_document / read_slide, with
                                      the preview files written into `outputs` (the chat's outputs folder, never
                                      overwriting): a spectrum plot, a FITS image / spectrum, a slide thumbnail
  short_description(path, settings)   one line for an uploaded file (no preview, a smaller scan budget)

`settings` is the `science` section (engine/core/settings/ ScienceSettings).
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.formats.scientific_files import ScienceError
from engine.formats.scientific_files.detect import science_family
from engine.formats.scientific_files.textio import budget_from, human_bytes

UPLOAD_SCAN_FRACTION = 4                 # an upload's line is computed on a quarter of the scan budget


def _spectrum(path: Path, settings, outputs: Path | None) -> tuple[str, list[Path]]:
    from engine.formats.scientific_files.ftir import analyse, peak_table
    from engine.formats.scientific_files.plot import line_plot, unique_output
    from engine.formats.scientific_files.spectra import read_spectrum

    spectrum = read_spectrum(path)
    analysis = analyse(spectrum, max(1, int(settings.max_peaks)))
    x = analysis.x
    lines = [f"Spectrum file {path.name} ({human_bytes(path.stat().st_size)}), read as {spectrum.source.strip()}"]
    if spectrum.title:
        lines.append(f"Title: {spectrum.title[:200]}")
    lines.append(f"x: {analysis.x_unit} ({analysis.x_note}); range {x.min():.1f} - {x.max():.1f}; {x.size:,} points; "
                 + (f"resolution {analysis.resolution:g} cm-1 (stated)" if analysis.resolution else
                    f"data spacing {analysis.spacing:.3g} (resolution not stated)"))
    lines.append(f"y: {analysis.y_label} -> read as {analysis.y_kind} ({analysis.y_note}); "
                 f"values {float(analysis.y.min()):.4g} .. {float(analysis.y.max()):.4g}")
    for key, value in list(spectrum.metadata.items())[:12]:
        lines.append(f"{key}: {value}")
    lines += [f"({note})" for note in spectrum.notes]
    infrared = analysis.x_unit == "cm-1" and x.max() > 400 and x.min() < 4000
    lines += peak_table(analysis)
    files: list[Path] = []
    if outputs is not None:
        stem = re.sub(r"[^\w\-]+", "_", path.stem)[:60] or "spectrum"
        markers = [(p.wavenumber, p.value, str(i)) for i, p in enumerate(analysis.peaks, 1)]
        target = line_plot(x, analysis.y, unique_output(outputs, f"{stem}_spectrum", ".png"),
                           title=f"{path.name}" + (f" - {spectrum.title[:60]}" if spectrum.title else ""),
                           xlabel="Wavenumber (cm-1)" if analysis.x_unit == "cm-1" else analysis.x_unit,
                           ylabel=analysis.y_label, decreasing_x=infrared,
                           markers=markers, width=int(settings.plot_px),
                           height=max(300, int(settings.plot_px) // 2))
        files.append(target)
        lines.append(f"Spectrum plot ({'wavenumbers decreasing left to right, ' if infrared else ''}peaks numbered as "
                     f"in the table): {target}")
    return "\n".join(lines), files


def describe(path: Path, settings, outputs: Path | None = None, show_identifiers: bool = False) -> tuple[str, list[Path]]:
    family = science_family(path)
    if family is None:
        raise ScienceError(f"{path.name} is not a scientific file read here")
    budget = budget_from(settings)
    if family == "sequence":
        from engine.domains.science.bioinformatics.formats.sequences import describe as run
        return run(path, budget), []
    if family == "alignment":
        from engine.domains.science.bioinformatics.formats.alignments import describe as run
        return run(path, budget), []
    if family == "variants":
        from engine.domains.science.bioinformatics.formats.variants import describe as run
        return run(path, budget), []
    if family == "features":
        from engine.domains.science.bioinformatics.formats.features import describe as run
        return run(path, budget), []
    if family == "singlecell":
        from engine.domains.science.bioinformatics.formats.singlecell import describe as run
        return run(path, budget), []
    if family == "structure":
        from engine.domains.science.bioinformatics.formats.structures import describe as run
        return run(path, budget), []
    if family == "genomics":
        from engine.domains.science.bioinformatics.formats.genomics import describe as run
        from engine.formats.scientific_files.detect import genomics_kind
        return run(path, budget, genomics_kind(path) or ""), []
    if family == "fits":
        from engine.formats.scientific_files.fits import describe as run
        return run(path, outputs, int(settings.preview_px))
    if family == "spectrum":
        return _spectrum(path, settings, outputs)
    if family == "instrument":
        from engine.formats.scientific_files.instruments import describe as run
        return run(path, outputs, int(settings.plot_px))
    from engine.formats.scientific_files.slides import describe as run
    return run(path, outputs, int(settings.thumbnail_px), show_identifiers=show_identifiers)


def short_description(path: Path, settings) -> str:
    family = science_family(path)
    if family is None:
        raise ScienceError(f"{path.name} is not a scientific file read here")
    budget = budget_from(settings)
    budget.max_bytes = max(1024 * 1024, budget.max_bytes // UPLOAD_SCAN_FRACTION)
    budget.max_seconds = max(0.5, budget.max_seconds / UPLOAD_SCAN_FRACTION)
    if family == "sequence":
        from engine.domains.science.bioinformatics.formats.sequences import short_description as run
        return run(path, budget)
    if family == "alignment":
        from engine.domains.science.bioinformatics.formats.alignments import short_description as run
        return run(path, budget)
    if family == "variants":
        from engine.domains.science.bioinformatics.formats.variants import short_description as run
        return run(path, budget)
    if family == "features":
        from engine.domains.science.bioinformatics.formats.features import short_description as run
        return run(path, budget)
    if family == "singlecell":
        from engine.domains.science.bioinformatics.formats.singlecell import short_description as run
        return run(path, budget)
    if family == "structure":
        from engine.domains.science.bioinformatics.formats.structures import short_description as run
        return run(path, budget)
    if family == "genomics":
        from engine.domains.science.bioinformatics.formats.genomics import short_description as run
        from engine.formats.scientific_files.detect import genomics_kind
        return run(path, budget, genomics_kind(path) or "")
    if family == "fits":
        from engine.formats.scientific_files.fits import short_description as run
        return run(path)
    if family == "spectrum":
        from engine.formats.scientific_files.ftir import analyse
        from engine.formats.scientific_files.spectra import read_spectrum

        spectrum = read_spectrum(path)
        analysis = analyse(spectrum, 8)
        top = ", ".join(f"{p.wavenumber:.0f}" for p in sorted(analysis.peaks, key=lambda p: -p.prominence)[:5])
        return (f"Spectrum ({spectrum.source.strip()}): {analysis.x.min():.0f}-{analysis.x.max():.0f} "
                f"{analysis.x_unit}, {analysis.x.size:,} points, {analysis.y_kind}"
                + (f", main peaks {top}" if top else ""))
    if family == "instrument":
        from engine.formats.scientific_files.instruments import short_description as run
        return run(path)
    from engine.formats.scientific_files.slides import short_description as run
    return run(path)
