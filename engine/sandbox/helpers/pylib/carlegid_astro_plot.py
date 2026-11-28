"""
Charts of carlegid_astro with matplotlib (Agg, no window): every point drawn is computed by carlegid_astro.

    sky_chart(place, time, path)          the sky dome (zenith at the centre, north up, east LEFT as seen looking
                                          up): stars of the embedded list or of the user's catalogue sized by
                                          magnitude, the figures of the best-known asterisms, planets, Moon, Sun
    sun_path_chart(place, year, path)     altitude vs azimuth of the Sun on the solstices and equinoxes, hour marks
    day_length_chart(place, year, path)   day length through the year
    analemma_chart(year, path)            equation of time vs declination (the figure-eight)
    tide_chart(times, levels, path)       a tide curve
    sky_animation(place, start, hours, path)   the sky turning over a night (GIF with Pillow, MP4 with FFmpeg)

The format follows the file's extension: .png, .svg, .pdf (.gif / .mp4 for the animation). Files are never
overwritten: the caller passes a free path.
"""

from __future__ import annotations

import math

import numpy as np

import carlegid_astro as ga
import carlegid_astro_stars as catalogue


def _pyplot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


PLANET_COLOURS = {"mercury": "#9e9e9e", "venus": "#e8d27a", "mars": "#d0533a", "jupiter": "#d8a46a",
                  "saturn": "#c9b37a", "uranus": "#7ec8c8", "neptune": "#5a7fd6"}


def _project(alt: np.ndarray, az: np.ndarray):
    """Azimuthal equidistant projection of the dome: r = 90 - alt, north up, east to the LEFT (looking up)."""
    r = 90.0 - alt
    theta = np.radians(az)
    return -r * np.sin(theta), r * np.cos(theta)


def _sky_frame(ax, title: str):
    from matplotlib.patches import Circle

    ax.add_patch(Circle((0, 0), 90, facecolor="#0b1a33", edgecolor="none", zorder=0))
    for alt in (0, 30, 60):
        circle = np.linspace(0, 2 * math.pi, 361)
        ax.plot((90 - alt) * np.cos(circle), (90 - alt) * np.sin(circle), color="#5a6b8c" if alt else "#c0c8d8",
                lw=0.6 if alt else 1.2)
    for label, az in (("N", 0), ("NE", 45), ("E", 90), ("SE", 135), ("S", 180), ("SW", 225), ("W", 270), ("NW", 315)):
        x, y = _project(np.array([-6.0]), np.array([float(az)]))
        ax.text(x[0], y[0], label, color="black", ha="center", va="center", fontsize=10, fontweight="bold")
    ax.set_xlim(-100, 100)
    ax.set_ylim(-100, 100)
    ax.set_aspect("equal")
    ax.axis("off")
    ax.set_title(title, fontsize=11)


def sky_chart(place: ga.Place, time_value, path: str, magnitude_limit: float = 4.5, labels_to: float = 1.6) -> dict:
    """The sky above a place at an instant (see the module docstring)."""
    from astropy.coordinates import SkyCoord
    import astropy.units as u

    plt = _pyplot()
    t = ga.parse_time(time_value, place.timezone)
    fig, ax = plt.subplots(figsize=(9, 9.6))
    when = ga.iso_local(t, place.timezone, seconds=False) if place.timezone else ga.iso_utc(t, False)
    _sky_frame(ax, f"Sky over {place.name or f'{place.latitude:.2f}, {place.longitude:.2f}'} — {when}")
    rows = [r for r in ga.star_table() if r["kind"] == "star" and r["mag"] <= magnitude_limit]
    names = [r["name"] for r in rows]
    extra = [r for r in ga._external if r[3] <= magnitude_limit]
    ra = np.array([r["ra"] for r in rows] + [e[1] for e in extra])
    dec = np.array([r["dec"] for r in rows] + [e[2] for e in extra])
    mag = np.array([r["mag"] for r in rows] + [e[3] for e in extra])
    horizontal = ga.altaz(SkyCoord(ra * u.deg, dec * u.deg, frame="icrs"), t, place)
    alt, az = horizontal.alt.deg, horizontal.az.deg
    up = alt > 0
    x, y = _project(alt, az)
    sizes = np.clip(6.0 - mag, 0.3, 8.0) ** 2 * 1.6
    ax.scatter(x[up], y[up], s=sizes[up], c="white", edgecolors="none", zorder=3)
    position = {name: (x[k], y[k], up[k]) for k, name in enumerate(names)}
    for figure in catalogue.FIGURES.values():
        previous = None
        for name in figure:
            if name is None or name not in position:
                previous = None
                continue
            if previous is not None and position[previous][2] and position[name][2]:
                ax.plot([position[previous][0], position[name][0]], [position[previous][1], position[name][1]],
                        color="#6f87b5", lw=0.8, zorder=2)
            previous = name
    shown = 0
    for k, name in enumerate(names):
        if up[k] and mag[k] <= labels_to:
            ax.text(x[k] + 1.5, y[k] + 1.5, name, color="#dfe6f2", fontsize=7, zorder=4)
            shown += 1
    bodies = []
    for body in ga.PLANETS + ("moon", "sun"):
        h = ga.altaz(ga.skycoord_of(body, t, place), t, place)
        a, z = float(h.alt.deg), float(h.az.deg)
        if a <= 0:
            continue
        bx, by = _project(np.array([a]), np.array([z]))
        colour = {"moon": "#f2f2f2", "sun": "#ffd84a"}.get(body, PLANET_COLOURS.get(body, "white"))
        ax.scatter(bx, by, s=160 if body in ("moon", "sun") else 50, c=colour, edgecolors="black", zorder=5)
        ax.text(bx[0] + 2, by[0] - 4, body.title(), color=colour, fontsize=8, fontweight="bold", zorder=6)
        bodies.append({"body": body, "altitude": round(a, 1), "azimuth": round(z, 1)})
    fig.text(0.5, 0.02, f"Stars to magnitude {magnitude_limit}; circles at altitude 0°, 30°, 60°; east is on the left "
                        "(map held overhead). Computed by CarlEgid (astropy, " + ga.ephemeris_label().split(" (")[0] + ").",
             fontsize=7, color="black", ha="center")
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return {"path": path, "stars_above_horizon": int(up.sum()), "labelled": shown, "bodies_up": bodies}


def sun_path_chart(place: ga.Place, year: int, path: str) -> dict:
    """The Sun's path (altitude vs azimuth) on the equinox and solstice days with hourly marks (local mean time)."""
    from astropy.coordinates import get_sun
    from astropy.time import Time
    import astropy.units as u

    plt = _pyplot()
    seasons = {e["event"]: e["utc"] for e in ga.seasons(year)["events"] if "equinox" in e["event"] or "solstice" in e["event"]}
    fig, ax = plt.subplots(figsize=(10, 5.5))
    for label in ("June solstice", "March equinox", "December solstice"):
        if label not in seasons:
            continue
        day = Time(seasons[label][:10] + "T00:00:00", scale="utc") - (place.longitude / 15) * u.hour
        times = day + np.linspace(0, 24, 289) * u.hour
        h = ga.altaz(get_sun(times), times, place)
        alt, az = h.alt.deg, h.az.deg
        visible = alt > -2
        ax.plot(np.where(visible, az, np.nan), np.where(visible, alt, np.nan), label=label.replace("March ", ""))
        for k in range(0, 289, 12):
            if alt[k] > 0:
                ax.plot(az[k], alt[k], "k.", ms=3)
                ax.annotate(f"{k // 12}h", (az[k], alt[k]), fontsize=6, xytext=(0, 4), textcoords="offset points")
    ax.set_xlim(0, 360)
    ax.set_ylim(0, 90)
    ax.set_xticks(range(0, 361, 45), ["N", "NE", "E", "SE", "S", "SW", "W", "NW", "N"])
    ax.set_xlabel("azimuth")
    ax.set_ylabel("altitude (°)")
    ax.grid(alpha=0.3)
    ax.legend()
    ax.set_title(f"Path of the Sun — {place.name or ''} lat {place.latitude:.2f}°, {year} (local mean solar time)")
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return {"path": path}


def day_length_chart(place: ga.Place, year: int, path: str) -> dict:
    import datetime as dt

    plt = _pyplot()
    rows = ga.day_length_year(place, year)
    dates = [dt.date.fromisoformat(r["date"]) for r in rows]
    hours = [r["day_length_hours"] for r in rows]
    fig, ax = plt.subplots(figsize=(10, 4.5))
    ax.plot(dates, hours)
    ax.set_ylabel("hours of daylight")
    ax.set_ylim(0, 24)
    ax.grid(alpha=0.3)
    longest, shortest = int(np.argmax(hours)), int(np.argmin(hours))
    ax.annotate(f"{hours[longest]:.2f} h", (dates[longest], hours[longest]), xytext=(0, 6), textcoords="offset points")
    ax.annotate(f"{hours[shortest]:.2f} h", (dates[shortest], hours[shortest]), xytext=(0, -12), textcoords="offset points")
    ax.set_title(f"Day length — {place.name or ''} latitude {place.latitude:.2f}°, {year}")
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return {"path": path, "longest": rows[longest], "shortest": rows[shortest]}


def analemma_chart(year: int, path: str, step_days: int = 3) -> dict:
    from astropy.coordinates import get_sun
    from astropy.time import Time
    import astropy.units as u

    plt = _pyplot()
    days = np.arange(0, 365, step_days)
    times = Time(f"{year}-01-01T12:00:00", scale="utc") + days * u.day
    eot = np.array([ga.equation_of_time(t) for t in times])
    dec = get_sun(times).dec.deg
    fig, ax = plt.subplots(figsize=(5, 8))
    ax.plot(eot, dec)
    ax.set_xlabel("equation of time (minutes, sundial − clock)")
    ax.set_ylabel("declination of the Sun (°)")
    ax.grid(alpha=0.3)
    ax.set_title(f"Analemma {year}")
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return {"path": path, "eot_range_minutes": [round(float(eot.min()), 2), round(float(eot.max()), 2)]}


def tide_chart(times, levels, path: str, title: str = "Tide prediction") -> dict:
    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(times.to_datetime(), levels)
    ax.set_ylabel("level")
    ax.grid(alpha=0.3)
    ax.set_title(title + " (UTC)")
    fig.autofmt_xdate()
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return {"path": path}


def sky_animation(place: ga.Place, start, hours: float, path: str, frames: int = 48, ffmpeg: str = "") -> dict:
    """The sky turning over `hours` (stars, planets, Moon): GIF (Pillow) or MP4 (FFmpeg when given)."""
    from astropy.coordinates import SkyCoord
    import astropy.units as u
    import matplotlib.animation as animation

    plt = _pyplot()
    t0 = ga.parse_time(start, place.timezone)
    rows = [r for r in ga.star_table() if r["kind"] == "star" and r["mag"] <= 4.0]
    stars = SkyCoord([r["ra"] for r in rows] * u.deg, [r["dec"] for r in rows] * u.deg, frame="icrs")
    mags = np.array([r["mag"] for r in rows])
    frames = int(min(max(frames, 4), 240))
    fig, ax = plt.subplots(figsize=(6, 6.4))
    points = ax.scatter([], [], s=[], c="white")
    planets = ax.scatter([], [], s=40, c="#ffcc66")
    _sky_frame(ax, "")

    def draw(k):
        t = t0 + hours * k / max(frames - 1, 1) * u.hour
        h = ga.altaz(stars, t, place)
        x, y = _project(h.alt.deg, h.az.deg)
        up = h.alt.deg > 0
        points.set_offsets(np.column_stack([x[up], y[up]]))
        points.set_sizes((np.clip(6.0 - mags[up], 0.3, 8.0) ** 2) * 1.2)
        bodies = []
        for body in ga.PLANETS + ("moon",):
            b = ga.altaz(ga.skycoord_of(body, t, place), t, place)
            if float(b.alt.deg) > 0:
                bodies.append(_project(np.array([float(b.alt.deg)]), np.array([float(b.az.deg)])))
        planets.set_offsets(np.array([[bx[0], by[0]] for bx, by in bodies]) if bodies else np.empty((0, 2)))
        ax.set_title(ga.iso_local(t, place.timezone, False) if place.timezone else ga.iso_utc(t, False), fontsize=10)
        return points, planets

    movie = animation.FuncAnimation(fig, draw, frames=frames, blit=False)
    if path.lower().endswith(".mp4"):
        if ffmpeg:
            plt.rcParams["animation.ffmpeg_path"] = ffmpeg
        movie.save(path, writer=animation.FFMpegWriter(fps=12))
    else:
        movie.save(path, writer=animation.PillowWriter(fps=8))
    plt.close(fig)
    return {"path": path, "frames": frames}
