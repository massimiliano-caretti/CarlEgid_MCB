/**
 * The "Earth from orbit" wallpaper (the owner, 2026-11-27): a full orbit around the Earth, seen as from a spacecraft
 * with no window frame. The camera flies the ISS's orbit (420 km up, 51.6 degrees of inclination, one orbit every 92
 * minutes) and passes over Italy when the page opens, looking ahead and a little down, so a slice of the planet fills
 * the bottom of the work area. The Sun, the Moon (with its phase) and the turn of the Earth are the real ones of the
 * date and time (low-precision ephemerides, about a degree), so opening it in the evening shows Italy at night.
 *
 * Drawn in one WebGL fragment shader (no library): ray / sphere for the planet; NASA's Blue Marble for the surface and
 * NASA's Earth at Night for the city lights (interface/assets/earth/, public domain); clouds from a drifting 3D noise,
 * with their shadows on the ground; the atmosphere by single scattering (Rayleigh and Mie, marched along the ray: the
 * blue limb, red sunsets, a reddened Sun and Moon near the limb, warm light on the ground near the terminator); the
 * Sun's glint on the oceans; the Moon lit by the Sun (its real phase) with earthshine, lighting the clouds at night;
 * the Milky Way along the real galactic plane, and stars of several colours, hidden by the glare of the day side as a
 * camera would. Loaded only while this wallpaper is chosen (state/appearance.js); at most FPS frames a second (the real
 * motion is slow) at a reduced resolution, paused while the page is hidden, one still frame for reduced motion.
 *
 *   startEarth(host)   draws into a canvas behind the content of `host` (the work area); returns stop()
 */

const ORBIT_S = 5520;           // one orbit in seconds: 92 minutes, the real period of the ISS (owner, 27/11)
const FPS = 10;                 // the real motion is slow: ten frames a second are smooth and cheap
const MAX_PIXELS = 1280 * 720;  // the canvas is drawn at most this large and scaled by CSS
const ASSETS = "assets/earth/";
const SKY_EVERY_MS = 60_000;    // the Sun and the Moon are placed again every minute
const LIVE_WAIT_MS = 4000;      // the first frame waits this long at most for the ISS's elements and today's clouds
const DAY_SINE = 0.25;          // "Always day": the Sun at least 15 degrees up over the point below the station
const NIGHT_SINE = 0.20;        // "Always night": at least 12 degrees down (no twilight left)
const JUMP_FADE_MS = 1200;      // the fade when a day (night) stretch ends and the view moves on to the next one

import { appState } from "../state/app_state.js";
import { appearanceOf } from "../state/appearance.js";

const VERTEX = `
attribute vec2 corner;
varying vec2 screen;
void main() { screen = corner; gl_Position = vec4(corner, 0.0, 1.0); }`;

const FRAGMENT = `
precision highp float;
varying vec2 screen;
uniform sampler2D day, night, cloudMap;
uniform float time, aspect, spin, liveClouds;
uniform vec3 eye, ahead;                       // where the ISS is and where it goes (equatorial frame, Earth radii)
uniform vec3 sun, moon;                         // directions in the equatorial frame (z = the north pole)
const float PI = 3.14159265;
const float TOP = 1.012;                        // the top of the air: 76 km
const float HR = 0.0013, HM = 0.0002;           // scale heights of the air (8 km, Rayleigh) and the haze (1.2 km, Mie)
const vec3 RAYLEIGH = vec3(36.9, 86.0, 210.9);  // per Earth radius, from 5.8 / 13.5 / 33.1 e-6 per metre
const float MIE = 18.0;
const float SUN_POWER = 9.0;
const vec3 GALACTIC_POLE = vec3(-0.8676, -0.1981, 0.4560);     // RA 192.86, Dec 27.13 (J2000)
const vec3 GALACTIC_CENTRE = vec3(-0.0550, -0.8734, -0.4839);  // RA 266.40, Dec -28.94 (Sagittarius)

float hash(vec3 p) { p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float noise(vec3 x) {
  vec3 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(hash(i), hash(i + vec3(1, 0, 0)), f.x), mix(hash(i + vec3(0, 1, 0)), hash(i + vec3(1, 1, 0)), f.x), f.y),
             mix(mix(hash(i + vec3(0, 0, 1)), hash(i + vec3(1, 0, 1)), f.x), mix(hash(i + vec3(0, 1, 1)), hash(i + vec3(1, 1, 1)), f.x), f.y), f.z);
}
float fbm(vec3 q) {
  float a = 0.5, s = 0.0;
  for (int k = 0; k < 5; k++) { s += a * noise(q); q = q * 2.03 + vec3(1.7, 9.2, 3.1); a *= 0.5; }
  return s;
}
float clouds(vec3 p) {                          // stretched along the latitudes as the real bands are, with swirls
  vec3 q = vec3(p.x, p.y, p.z * 1.7) * 7.5 + vec3(time * 0.0004, 0.0, time * 0.0002);
  q += 0.6 * vec3(noise(q * 0.5), noise(q * 0.5 + 4.0), noise(q * 0.5 + 8.0));
  return smoothstep(0.50, 0.70, fbm(q) + 0.03 * noise(q * 8.0));
}
vec2 mapOf(vec3 f) { return vec2(atan(f.y, f.x) / (2.0 * PI) + 0.5, 0.5 - asin(clamp(f.z, -1.0, 1.0)) / PI); }
float cloudsAt(vec3 f) {                        // today's clouds and snow where the satellites saw, else drawn
  float drawn = clouds(f);
  if (liveClouds < 0.5) return drawn;
  vec4 seen = texture2D(cloudMap, mapOf(f));
  // the map has about 20 km a pixel: fractal detail at its edges gives the clouds their ragged shape up close
  float detail = noise(f * 140.0) * 0.6 + noise(f * 420.0) * 0.4 - 0.5;
  float real = smoothstep(0.18, 0.80, seen.r + detail * 0.45 * (1.0 - abs(seen.r * 2.0 - 1.0)));
  return mix(drawn, real, seen.g);
}
vec2 sphere(vec3 o, vec3 d, float r) {          // the two distances along the ray, or (-1, -1)
  float b = dot(o, d), c = dot(o, o) - r * r, h = b * b - c;
  if (h < 0.0) return vec2(-1.0);
  h = sqrt(h); return vec2(-b - h, -b + h);
}
vec3 sunlight(vec3 p) {                         // the Sun's light reaching p through the air (dark in the Earth's shadow)
  if (sphere(p, sun, 1.0).x > 0.0) return vec3(0.0);
  float far = sphere(p, sun, TOP).y, step = far / 4.0, r = 0.0, m = 0.0;
  for (int j = 0; j < 4; j++) {
    float h = length(p + sun * (step * (float(j) + 0.5))) - 1.0;
    r += exp(-max(h, 0.0) / HR) * step; m += exp(-max(h, 0.0) / HM) * step;
  }
  return exp(-(RAYLEIGH * r + MIE * 1.1 * m));
}
// Single scattering along the ray from o, up to far: the light the air adds (returned) and lets through (transmit)
vec3 scatter(vec3 o, vec3 d, float far, out vec3 transmit) {
  vec2 a = sphere(o, d, TOP);
  float start = max(a.x, 0.0), end = min(a.y, far);
  transmit = vec3(1.0);
  if (end <= start) return vec3(0.0);
  float step = (end - start) / 18.0, depthR = 0.0, depthM = 0.0;
  vec3 sumR = vec3(0.0), sumM = vec3(0.0);
  for (int i = 0; i < 18; i++) {
    vec3 p = o + d * (start + step * (float(i) + 0.5));
    float h = max(length(p) - 1.0, 0.0);
    float dr = exp(-h / HR) * step, dm = exp(-h / HM) * step;
    depthR += dr; depthM += dm;
    vec3 seen = exp(-(RAYLEIGH * depthR + MIE * 1.1 * depthM)) * sunlight(p);
    sumR += dr * seen; sumM += dm * seen;
  }
  transmit = exp(-(RAYLEIGH * depthR + MIE * 1.1 * depthM));
  float mu = dot(d, sun), g = 0.76;
  float phaseR = 3.0 / (16.0 * PI) * (1.0 + mu * mu);
  float phaseM = 3.0 / (8.0 * PI) * ((1.0 - g * g) * (1.0 + mu * mu)) / ((2.0 + g * g) * pow(1.0 + g * g - 2.0 * g * mu, 1.5));
  return SUN_POWER * (sumR * RAYLEIGH * phaseR + sumM * MIE * phaseM);
}
vec3 stars(vec3 ray) {                          // three layers of stars, of colours from red to blue
  vec3 sum = vec3(0.0);
  for (int k = 0; k < 3; k++) {
    float scale = 260.0 * pow(2.2, float(k));
    vec3 cell = floor(ray * scale);
    float h = hash(cell + float(k) * 13.0);
    if (h > 0.9975 - float(k) * 0.0012) {
      float bright = pow(hash(cell + 5.0), 6.0) * 2.5 + 0.15;
      vec3 tint = mix(vec3(1.0, 0.72, 0.5), vec3(0.72, 0.82, 1.0), hash(cell + 9.0));
      sum += tint * bright / (1.0 + float(k));
    }
  }
  return sum;
}
vec3 milkyWay(vec3 ray) {                       // the band along the galactic plane, brighter towards its centre
  float off = dot(ray, GALACTIC_POLE);
  float band = exp(-off * off / 0.018);
  float core = pow(max(dot(ray, GALACTIC_CENTRE), 0.0), 4.0);
  float cloud = fbm(ray * 7.0), dust = smoothstep(0.45, 0.75, fbm(ray * 13.0 + 3.0)) * exp(-off * off / 0.002);
  return vec3(0.72, 0.76, 0.92) * band * (0.35 + 1.4 * core) * (0.5 + cloud) * (1.0 - 0.75 * dust) * 0.09;
}
vec3 moonDisc(vec3 ray, vec3 through) {         // the Moon lit by the Sun (its real phase), earthshine on the dark part
  float radius = 0.0090;                        // 0.52 degrees: about twice the real 0.26, to be seen
  float c = dot(ray, moon);
  if (c < cos(radius)) return vec3(0.0);
  vec3 u = (ray - moon * c) / sin(radius);
  vec3 normal = u - moon * sqrt(max(0.0, 1.0 - dot(u, u)));
  float lit = max(dot(normal, sun), 0.0);
  float seas = smoothstep(0.45, 0.65, fbm(u * 3.0 + moon * 7.0));
  float albedo = 0.75 - 0.3 * seas + 0.1 * noise(u * 24.0);
  return through * vec3(1.0, 0.97, 0.92) * albedo * (lit * 1.8 + 0.015);
}

void main() {
  vec3 radial = normalize(eye);
  float pitch = radians(10.0);                 // the horizon in the upper half: a slice of the planet below
  vec3 forward = normalize(ahead * cos(pitch) - radial * sin(pitch));
  vec3 right = normalize(cross(forward, radial));
  vec3 up = cross(right, forward);
  float fov = tan(radians(26.0));
  vec3 ray = normalize(forward + (screen.x * aspect * fov) * right + (screen.y * fov) * up);
  float phase = 0.5 * (1.0 - dot(sun, moon));  // the lit share of the Moon seen from the Earth

  vec3 color = vec3(0.0), through;
  vec2 ground = sphere(eye, ray, 1.0);
  if (ground.x > 0.0) {
    vec3 n = normalize(eye + ray * ground.x);
    vec3 f = vec3(n.x * cos(spin) + n.y * sin(spin), -n.x * sin(spin) + n.y * cos(spin), n.z);
    vec3 sunHere = vec3(sun.x * cos(spin) + sun.y * sin(spin), -sun.x * sin(spin) + sun.y * cos(spin), sun.z);
    vec2 uv = mapOf(f);
    vec3 land = pow(texture2D(day, uv).rgb, vec3(1.25));
    vec3 lights = texture2D(night, uv).rgb;
    float light = dot(n, sun);
    vec3 beam = sunlight(n * 1.0005);          // reddened near the terminator, nothing in the Earth's shadow
    // white balance (an eye, a camera): the light is white while the Sun is high, warm only when it is low
    beam = mix(vec3(max(beam.r, max(beam.g, beam.b))), beam, smoothstep(0.35, 0.02, light));
    float dark = 1.0 - smoothstep(-0.12, 0.10, light);
    float moonlight = 0.03 * phase * max(dot(n, moon), 0.0);
    float shade = 1.0 - 0.45 * cloudsAt(normalize(f + sunHere * 0.006));             // the clouds' shadows
    vec3 surface = land * (0.01 + moonlight + 2.2 * beam * max(light, 0.0) * shade);
    float water = step(land.b, 0.25) * step(land.r * 1.25, land.b) * step(land.g * 1.05, land.b);
    surface += water * beam * vec3(1.0, 0.92, 0.75) * pow(max(dot(reflect(sun, n), ray), 0.0), 120.0) * 0.55;
    surface += pow(lights, vec3(2.2)) * vec3(1.9, 1.55, 1.05) * dark;                 // the cities at night
    float cover = cloudsAt(f);
    vec3 cloud = vec3(0.95, 0.96, 1.0) * (0.004 + moonlight * 3.0 + 1.9 * beam * max(light + 0.04, 0.0));
    surface = mix(surface, cloud, cover * 0.85);
    vec3 air = scatter(eye, ray, ground.x, through);
    through = mix(vec3(dot(through, vec3(0.2126, 0.7152, 0.0722))), through, 0.35);   // a camera's white balance
    color = surface * through + air;
  } else {
    color = scatter(eye, ray, 1e3, through);   // the limb and the air seen against space
    // airglow: the thin green line above the night side, as in the photographs from the ISS
    float closest = length(eye + ray * max(dot(-eye, ray), 0.0)) - 1.0;
    float night = 1.0 - smoothstep(-0.2, 0.05, dot(normalize(eye + ray * max(dot(-eye, ray), 0.0)), sun));
    color += vec3(0.20, 0.55, 0.28) * exp(-abs(closest - 0.0075) * 1400.0) * 0.18 * night;
    // the sky: what the glare of the lit Earth below leaves of the stars and the Milky Way (a camera's exposure)
    float exposure = 1.0 - 0.9 * smoothstep(-0.15, 0.25, dot(radial, sun));
    color += (stars(ray) + milkyWay(ray)) * exposure * through;
    color += moonDisc(ray, through);
    float glare = max(dot(ray, sun), 0.0);
    color += through * vec3(1.0, 0.96, 0.88) * (smoothstep(0.99998, 0.99999, glare) * 40.0 + pow(glare, 60.0) * 0.35);
  }
  color = 1.0 - exp(-color * 1.25);             // tone mapping
  gl_FragColor = vec4(pow(color, vec3(1.0 / 1.15)), 1.0);
}`;

/** Days since J2000.0 (2000-01-01 12:00 UTC). */
function sinceJ2000(date) {
  return date.getTime() / 86_400_000 + 2440587.5 - 2451545.0;
}

/**
 * The Sun and the Moon as unit vectors in the equatorial frame, and the Greenwich sidereal time (radians), for `date`:
 * the low-precision formulas of the Astronomical Almanac (the Sun within 0.01 degrees, the Moon within about a degree).
 */
export function skyAt(date = new Date()) {
  const rad = Math.PI / 180, n = sinceJ2000(date);
  const tilt = (23.439 - 0.0000004 * n) * rad;
  const mean = 280.460 + 0.9856474 * n, anomaly = (357.528 + 0.9856003 * n) * rad;
  const along = (mean + 1.915 * Math.sin(anomaly) + 0.020 * Math.sin(2 * anomaly)) * rad;
  const sun = [Math.cos(along), Math.cos(tilt) * Math.sin(along), Math.sin(tilt) * Math.sin(along)];
  const moonMean = 218.316 + 13.176396 * n, moonAnomaly = (134.963 + 13.064993 * n) * rad;
  const moonNode = (93.272 + 13.229350 * n) * rad;
  const lon = (moonMean + 6.289 * Math.sin(moonAnomaly)) * rad, lat = 5.128 * Math.sin(moonNode) * rad;
  const ecliptic = [Math.cos(lat) * Math.cos(lon), Math.cos(lat) * Math.sin(lon), Math.sin(lat)];
  const moon = [ecliptic[0], Math.cos(tilt) * ecliptic[1] - Math.sin(tilt) * ecliptic[2],
    Math.sin(tilt) * ecliptic[1] + Math.cos(tilt) * ecliptic[2]];
  const sidereal = (((280.46061837 + 360.98564736629 * n) % 360) + 360) % 360 * rad;
  return { sun, moon, sidereal };
}

// --------------------------------------------------------------------------- //
// The ISS's real orbit (the owner, 27/11: "a real orbit, day and night")
// --------------------------------------------------------------------------- //

const MU = 398600.4418, RE = 6378.137, J2 = 1.08262668e-3, EARTH_KM = 6371.0;

/** The mean elements of a two-line element set (angles in radians, mean motion in rad/s, epoch in ms). */
export function parseTle(line1, line2) {
  const rad = Math.PI / 180, year = Number(line1.slice(18, 20)), day = Number(line1.slice(20, 32));
  return {
    epoch: Date.UTC(year < 57 ? 2000 + year : 1900 + year, 0, 1) + (day - 1) * 86_400_000,
    inclination: Number(line2.slice(8, 16)) * rad, node: Number(line2.slice(17, 25)) * rad,
    eccentricity: Number(`0.${line2.slice(26, 33).trim()}`), perigee: Number(line2.slice(34, 42)) * rad,
    anomaly: Number(line2.slice(43, 51)) * rad, motion: Number(line2.slice(52, 63)) * 2 * Math.PI / 86_400,
  };
}

/**
 * Position and velocity (km, km/s, equatorial frame) at `ms`: Kepler's orbit with the secular drift of the Earth's
 * flattening (J2: the node turns about 5 degrees a day westward, the perigee moves). Fresh elements (Celestrak, every
 * 6 hours) keep it within a few kilometres of the real station over a day, plenty for the view.
 */
export function propagate(elements, ms) {
  const { inclination: i, eccentricity: e, motion: n } = elements;
  const t = (ms - elements.epoch) / 1000;
  const a = Math.cbrt(MU / (n * n)), p = a * (1 - e * e), drift = 1.5 * J2 * (RE / p) ** 2 * n, s2 = Math.sin(i) ** 2;
  const node = elements.node - drift * Math.cos(i) * t;
  const perigee = elements.perigee + drift * (2 - 2.5 * s2) * t;
  const mean = elements.anomaly + (n + drift * Math.sqrt(1 - e * e) * (1 - 1.5 * s2)) * t;
  let E = mean;
  for (let k = 0; k < 8; k++) E -= (E - e * Math.sin(E) - mean) / (1 - e * Math.cos(E));
  const r = a * (1 - e * Math.cos(E)), root = Math.sqrt(1 - e * e);
  const x = a * (Math.cos(E) - e), y = a * root * Math.sin(E);
  const vx = -Math.sqrt(MU * a) / r * Math.sin(E), vy = Math.sqrt(MU * a) * root / r * Math.cos(E);
  const cN = Math.cos(node), sN = Math.sin(node), cP = Math.cos(perigee), sP = Math.sin(perigee);
  const cI = Math.cos(i), sI = Math.sin(i);
  const turn = (u, v) => [(cN * cP - sN * sP * cI) * u + (-cN * sP - sN * cP * cI) * v,
    (sN * cP + cN * sP * cI) * u + (-sN * sP + cN * cP * cI) * v, sP * sI * u + cP * sI * v];
  return { position: turn(x, y), velocity: turn(vx, vy) };
}

/** The point below the ISS (degrees; geocentric latitude) at `ms`, from its position and the sidereal time. */
export function groundPoint(position, sidereal) {
  const lon = (Math.atan2(position[1], position[0]) - sidereal) * 180 / Math.PI;
  return { lat: Math.asin(position[2] / Math.hypot(...position)) * 180 / Math.PI, lon: (((lon + 180) % 360) + 360) % 360 - 180 };
}

// --------------------------------------------------------------------------- //
// Without live data: an ISS-like orbit made to pass over Italy when the page opens
// --------------------------------------------------------------------------- //

const ITALY = { lat: 42.0, lon: 12.5 };
const TILT = 51.6;
const AIM_AHEAD = 7.0;           // degrees along the orbit from the point below the station to the middle of the view
export function overItaly(sidereal) {
  const rad = Math.PI / 180, lat = ITALY.lat * rad, lon = ITALY.lon * rad + sidereal, tilt = TILT * rad;
  const along = Math.asin(Math.sin(lat) / Math.sin(tilt));                     // the orbit's angle at Italy's latitude
  const node = lon - Math.atan2(Math.sin(along) * Math.cos(tilt), Math.cos(along));
  const phase = ((along - AIM_AHEAD * rad) / (2 * Math.PI) + 1) % 1;
  return (seconds) => {                        // position and direction of flight after `seconds`
    const angle = 2 * Math.PI * (phase + seconds / ORBIT_S), height = 1 + 420 / EARTH_KM;
    const turn = (v) => [Math.cos(node) * v[0] - Math.sin(node) * v[1], Math.sin(node) * v[0] + Math.cos(node) * v[1], v[2]];
    const radial = turn([Math.cos(angle), Math.sin(angle) * Math.cos(tilt), Math.sin(angle) * Math.sin(tilt)]);
    return { eye: radial.map((value) => value * height),
      ahead: turn([-Math.sin(angle), Math.cos(angle) * Math.cos(tilt), Math.cos(angle) * Math.sin(tilt)]) };
  };
}

/** The view of the ISS at `ms` from its elements: its place in Earth radii and its direction of flight. */
function issView(elements, ms) {
  const { position, velocity } = propagate(elements, ms);
  const length = Math.hypot(...position), radial = position.map((value) => value / length);
  const along = velocity.map((value, k) => value - radial[k] * (velocity[0] * radial[0] + velocity[1] * radial[1] + velocity[2] * radial[2]));
  const speed = Math.hypot(...along);
  return { eye: position.map((value) => value / EARTH_KM), ahead: along.map((value) => value / speed) };
}

function compile(gl, kind, source) {
  const shader = gl.createShader(kind);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader) || "shader");
  return shader;
}

/** The picture, reduced when the graphics card's largest texture is smaller (the day map is 8192 px wide). */
function fitted(gl, image) {
  const largest = gl.getParameter(gl.MAX_TEXTURE_SIZE) || 4096;
  if (image.width <= largest && image.height <= largest) return image;
  const scale = largest / Math.max(image.width, image.height);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(image.width * scale);
  canvas.height = Math.round(image.height * scale);
  canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas;
}

function texture(gl, unit, url) {
  const handle = gl.createTexture();
  gl.activeTexture(gl.TEXTURE0 + unit);
  gl.bindTexture(gl.TEXTURE_2D, handle);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([8, 12, 30, 255]));
  return new Promise((resolve) => {
    const image = new Image();
    image.onload = () => {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, handle);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, fitted(gl, image));
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);   // any size, WebGL 1 included
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      resolve();
    };
    image.onerror = () => resolve();            // the planet is drawn with the flat colour instead
    image.src = url;
  });
}

/** The live data from the engine (/api/earth/iss, /api/earth/clouds), null when it is off or unreachable. */
async function liveData(engine) {
  let client = engine();
  for (let waited = 0; !client && waited < 10_000; waited += 250) {   // the engine client comes a little after start-up
    await new Promise((resolve) => setTimeout(resolve, 250));
    client = engine();
  }
  if (!client) return { elements: null, clouds: null };
  const elements = await client.request("/api/earth/iss").then((tle) => parseTle(tle.line1, tle.line2)).catch(() => null);
  const clouds = await fetch(client.url("/api/earth/clouds"), { headers: client.authHeaders() })
    .then((answer) => (answer.ok ? answer.blob() : null)).then((blob) => (blob ? URL.createObjectURL(blob) : null))
    .catch(() => null);
  return { elements, clouds };
}

/**
 * Draws the orbit into a canvas behind `host`'s content; returns stop() (nothing is drawn without WebGL). `engine`
 * gives the engine client (state/appearance.js) for the live data: the ISS's real orbit and today's clouds.
 */
export function startEarth(host, engine = () => null) {
  const canvas = document.createElement("canvas");
  canvas.className = "earth-wallpaper";
  canvas.setAttribute("aria-hidden", "true");
  const gl = canvas.getContext("webgl", { antialias: false, alpha: false, powerPreference: "low-power" });
  if (!gl) return () => {};
  host.prepend(canvas);
  const program = gl.createProgram();
  gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX));
  gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAGMENT));
  gl.linkProgram(program);
  gl.useProgram(program);
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const corner = gl.getAttribLocation(program, "corner");
  gl.enableVertexAttribArray(corner);
  gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
  const at = (name) => gl.getUniformLocation(program, name);
  gl.uniform1i(at("day"), 0);
  gl.uniform1i(at("night"), 1);
  gl.uniform1i(at("cloudMap"), 2);
  gl.uniform1f(at("liveClouds"), 0);
  const still = () => document.documentElement.getAttribute("data-motion") === "reduce";
  let frame = 0, last = 0, placed = -Infinity, stopped = false, elements = null, cloudUrl = null;
  let offset = 0, moment = null, jumping = false;   // "day" / "night": the shift to that stretch of the orbit (ms)
  const started = performance.now(), opened = Date.now();
  const simulated = overItaly(skyAt(new Date(opened)).sidereal);
  const viewAt = (ms) => (elements ? issView(elements, ms) : simulated((ms - opened) / 1000));
  const sunAbove = (ms) => {                     // the Sun's height over the point below the station (its sine)
    const eye = viewAt(ms).eye, length = Math.hypot(...eye), sun = skyAt(new Date(ms)).sun;
    return (eye[0] * sun[0] + eye[1] * sun[1] + eye[2] * sun[2]) / length;
  };
  const fits = (want, ms) => want === "real" || (want === "day" ? sunAbove(ms) > DAY_SINE : sunAbove(ms) < -NIGHT_SINE);
  const nextStretch = (want, ms) => {            // the next moment of the real orbit in the day (night) wanted
    for (let step = 0; step <= 2 * ORBIT_S; step += 30) if (fits(want, ms + step * 1000)) return step * 1000;
    return 0;
  };

  const placeSky = (date) => {                   // the Sun and the Moon of now (they move slowly: once a minute)
    const sky = skyAt(date);
    gl.uniform3fv(at("sun"), sky.sun);
    gl.uniform3fv(at("moon"), sky.moon);
  };
  const resize = () => {
    const ratio = Math.min(window.devicePixelRatio || 1, 1.5);
    let width = Math.max(1, Math.round(canvas.clientWidth * ratio)), height = Math.max(1, Math.round(canvas.clientHeight * ratio));
    const scale = Math.min(1, Math.sqrt(MAX_PIXELS / (width * height)));
    width = Math.round(width * scale); height = Math.round(height * scale);
    if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
    gl.viewport(0, 0, width, height);
  };
  const draw = (now) => {
    resize();
    const want = appearanceOf(appState.get("preferences")).earthTime || "real";
    const real = opened + (now - started);
    if (want !== moment) {                       // a new choice: the stretch it asks for, at once
      moment = want;
      offset = want === "real" ? 0 : nextStretch(want, real);
      placed = -Infinity;
    } else if (!jumping && !fits(want, real + offset)) {
      jumping = true;                            // the stretch ended: fade out, on to the next one, fade in
      canvas.style.opacity = "0";
      setTimeout(() => {
        offset += nextStretch(want, real + offset + JUMP_FADE_MS);
        placed = -Infinity;
        canvas.style.opacity = "";
        jumping = false;
      }, JUMP_FADE_MS);
    }
    const seconds = (now - started) / 1000, date = new Date(real + offset);
    if (now - placed >= SKY_EVERY_MS) { placeSky(date); placed = now; }
    const view = viewAt(date.getTime());
    gl.uniform3fv(at("eye"), view.eye);
    gl.uniform3fv(at("ahead"), view.ahead);
    gl.uniform1f(at("spin"), skyAt(date).sidereal);
    gl.uniform1f(at("time"), seconds);
    gl.uniform1f(at("aspect"), canvas.width / canvas.height);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  };
  const tick = (now) => {
    if (stopped) return;
    frame = requestAnimationFrame(tick);
    if (document.hidden || now - last < 1000 / FPS) return;
    last = now;
    draw(now);
    if (still()) cancelAnimationFrame(frame);    // reduced motion: one still frame
  };
  const wake = () => { if (!stopped && !still()) { cancelAnimationFrame(frame); frame = requestAnimationFrame(tick); } };
  const onResize = () => { if (still()) draw(performance.now()); };
  window.addEventListener("resize", onResize);
  document.addEventListener("visibilitychange", wake);
  const live = liveData(engine).then(async (data) => {
    if (stopped) return;
    elements = data.elements;                    // the real ISS from now on (the simulated orbit until then)
    if (data.clouds) {
      cloudUrl = data.clouds;
      await texture(gl, 2, cloudUrl);
      if (!stopped) gl.uniform1f(at("liveClouds"), 1);
    }
  });
  // the first frame waits for the live data a little, so the view does not jump from the simulated orbit to the real one
  const waited = Promise.race([live, new Promise((resolve) => setTimeout(resolve, LIVE_WAIT_MS))]);
  Promise.all([texture(gl, 0, `${ASSETS}earth_day.jpg`), texture(gl, 1, `${ASSETS}earth_night.jpg`), waited])
    .then(() => { if (!stopped) frame = requestAnimationFrame(tick); });
  return () => {
    stopped = true;
    cancelAnimationFrame(frame);
    window.removeEventListener("resize", onResize);
    document.removeEventListener("visibilitychange", wake);
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    if (cloudUrl) URL.revokeObjectURL(cloudUrl);
    canvas.remove();
  };
}
