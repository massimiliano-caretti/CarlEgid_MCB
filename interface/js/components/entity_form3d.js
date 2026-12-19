/**
 * The Entity's living form drawn in 3D with three.js (F063): a sphere of light particles around a soft core, moved
 * by a smooth field. Loaded only by entity_avatar.js when the form is shown, three.js with it (the artifacts' own
 * vendored copy, served by the interface server as vendor/three.min.js: no download, no licence of its own).
 *
 *   loadThree(doc)              window.THREE, its script added once
 *   createForm3d(canvas, THREE) {draw(look, colors, time, level), resize(width, height, ratio), dispose()}, or
 *                               null when this browser gives no WebGL (entity_avatar.js then draws in 2D)
 *
 * Tiny GPU cost: POINTS particles and one quad, two short shaders, no textures, no antialias, a low-power context,
 * the pixel ratio capped at 2 (entity_avatar.js), transparent over the page.
 */

// the interface's vendor/ folder, resolved from this module whatever the page
export const THREE_URL = new URL("../../vendor/three.min.js", import.meta.url).href;
const POINTS = 1100;
let pending = null;

/** three.js, loaded once. @returns {Promise<any>} */
export function loadThree(doc = document) {
  const view = doc.defaultView || window;
  if (view.THREE) return Promise.resolve(view.THREE);
  pending ||= new Promise((resolve, reject) => {
    const script = doc.createElement("script");
    script.src = THREE_URL;
    script.async = true;
    script.onload = () => (view.THREE ? resolve(view.THREE) : reject(new Error("three.js not available")));
    script.onerror = () => { pending = null; reject(new Error("three.js could not be loaded")); };
    doc.head.append(script);
  });
  return pending;
}

const FIELD = /* glsl */ `
float field(vec3 p, float t) {
  return sin(p.x * 3.1 + t * 0.9 + sin(p.y * 2.3 - t * 0.7))
       * sin(p.y * 2.7 - t * 0.6 + sin(p.z * 3.3 + t * 0.5))
       * sin(p.z * 2.9 + t * 0.8 + sin(p.x * 1.9 - t * 0.4));
}`;

const VERTEX = /* glsl */ `
attribute float seed;
uniform float uTime, uSwirl, uEnergy, uBreathe, uLevel, uInward, uSize, uRatio;
varying float vShade;
varying float vFront;
${FIELD}
void main() {
  vec3 dir = normalize(position);
  float angle = uSwirl * (dir.y * 1.7 + 0.35 * sin(uTime * 0.7 + seed * 6.2831));
  float c = cos(angle), s = sin(angle);
  dir = vec3(c * dir.x + s * dir.z, dir.y, -s * dir.x + c * dir.z);
  float n = field(dir * 1.3, uTime);
  float ripple = 0.5 + 0.5 * sin(uTime * 2.4 - dir.y * 5.0 + seed * 3.0);
  float r = 0.82 + uBreathe + uEnergy * n + uLevel * (0.08 + 0.14 * n) - uInward * (0.1 + 0.06 * ripple);
  vec4 view = modelViewMatrix * vec4(dir * r, 1.0);
  gl_Position = projectionMatrix * view;
  gl_PointSize = uSize * uRatio * (0.55 + 0.45 * fract(seed * 7.31)) * (1.0 + 0.3 * uLevel) / -view.z;
  vShade = 0.5 + 0.5 * n;
  vFront = clamp(0.55 + 0.45 * normalize(view.xyz - (modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0)).xyz).z, 0.0, 1.0);
}`;

const FRAGMENT = /* glsl */ `
uniform vec3 uColor, uSecond;
uniform float uGlow, uLight;
varying float vShade;
varying float vFront;
void main() {
  float d = length(gl_PointCoord - 0.5);
  float alpha = smoothstep(0.5, 0.05, d) * uGlow * (0.35 + 0.65 * vFront);
  vec3 color = mix(uColor, uSecond, vShade * 0.6);
  color = mix(color, color * 0.9, uLight);
  gl_FragColor = vec4(color, min(1.0, alpha * mix(1.0, 1.25, uLight)));
}`;

const CORE_FRAGMENT = /* glsl */ `
uniform vec3 uColor;
uniform float uGlow, uLevel, uLight;
varying vec2 vUv;
void main() {
  float d = length(vUv - 0.5) * 2.0;
  float alpha = exp(-d * d * (5.0 - 1.5 * uLevel)) * (0.5 + 0.35 * uLevel) * uGlow * smoothstep(1.0, 0.6, d);
  gl_FragColor = vec4(uColor, alpha * mix(1.0, 0.45, uLight));
}`;

const CORE_VERTEX = /* glsl */ `
varying vec2 vUv;
void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;

/** Points spread evenly on the unit sphere (Fibonacci lattice) with a random seed each. */
function sphere(count) {
  const positions = new Float32Array(count * 3);
  const seeds = new Float32Array(count);
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let index = 0; index < count; index += 1) {
    const y = 1 - (index / (count - 1)) * 2;
    const radius = Math.sqrt(1 - y * y);
    positions.set([Math.cos(golden * index) * radius, y, Math.sin(golden * index) * radius], index * 3);
    seeds[index] = Math.random();
  }
  return { positions, seeds };
}

/** The 3D form on `canvas`, or null without WebGL. */
export function createForm3d(canvas, THREE) {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: false, powerPreference: "low-power",
      premultipliedAlpha: false, preserveDrawingBuffer: false });
  } catch (_) {
    return null;
  }
  renderer.setClearColor(0x000000, 0);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(32, 1, 0.1, 10);
  camera.position.set(0, 0, 4.2);
  const { positions, seeds } = sphere(POINTS);
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("seed", new THREE.BufferAttribute(seeds, 1));
  const uniforms = {
    uTime: { value: 0 }, uSwirl: { value: 0 }, uEnergy: { value: 0 }, uBreathe: { value: 0 }, uLevel: { value: 0 },
    uInward: { value: 0 }, uSize: { value: 9 }, uRatio: { value: 1 }, uGlow: { value: 0.6 }, uLight: { value: 0 },
    uColor: { value: new THREE.Color() }, uSecond: { value: new THREE.Color() },
  };
  const material = new THREE.ShaderMaterial({ uniforms, vertexShader: VERTEX, fragmentShader: FRAGMENT,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending });
  const field = new THREE.Points(geometry, material);
  const coreUniforms = { uColor: { value: new THREE.Color() }, uGlow: { value: 0.6 }, uLevel: { value: 0 },
    uLight: { value: 0 } };
  const coreMaterial = new THREE.ShaderMaterial({ uniforms: coreUniforms, vertexShader: CORE_VERTEX,
    fragmentShader: CORE_FRAGMENT, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending });
  const coreGeometry = new THREE.PlaneGeometry(2.6, 2.6);
  const core = new THREE.Mesh(coreGeometry, coreMaterial);
  scene.add(core, field);
  let light = null;
  let angle = 0;
  let lastTime = 0;
  let fieldTime = 0;

  return {
    kind: "3d",
    resize(width, height, ratio) {
      renderer.setPixelRatio(ratio);
      renderer.setSize(width, height, false);
      camera.aspect = width / Math.max(1, height);
      camera.updateProjectionMatrix();
      uniforms.uRatio.value = ratio;
      uniforms.uSize.value = Math.max(5, Math.min(16, width / 7));
    },
    /** One frame. look: entity_state.js's eased look; colors: its palette(); color: lookColor(); time in s; level:
     *  the voice 0..1. */
    draw(look, colors, color, time, level) {
      if (light !== colors.light) {                // a light page: the form darkens the page instead of lighting it
        light = colors.light;
        const blending = light ? THREE.NormalBlending : THREE.AdditiveBlending;
        material.blending = blending;
        coreMaterial.blending = blending;
        material.needsUpdate = coreMaterial.needsUpdate = true;
      }
      const dt = Math.max(0, Math.min(0.1, time - lastTime));
      lastTime = time;
      angle += look.spin * dt;
      const voice = level * look.voice;
      const breath = look.breathe * Math.sin(time * Math.PI * 2 * look.breatheHz);
      fieldTime += dt * look.speed;                // the field's own clock: a new state never jumps
      uniforms.uTime.value = fieldTime;
      uniforms.uSwirl.value = look.swirl;
      uniforms.uEnergy.value = look.energy;
      uniforms.uBreathe.value = breath;
      uniforms.uLevel.value = voice;
      uniforms.uInward.value = look.inward;
      uniforms.uGlow.value = look.glow;
      uniforms.uLight.value = light ? 1 : 0;
      uniforms.uColor.value.setRGB(color[0], color[1], color[2]);
      const second = colors.second;
      uniforms.uSecond.value.setRGB(second[0], second[1], second[2]);
      coreUniforms.uColor.value.setRGB(color[0], color[1], color[2]);
      coreUniforms.uGlow.value = look.glow;
      coreUniforms.uLevel.value = voice;
      coreUniforms.uLight.value = light ? 1 : 0;
      field.rotation.y = angle;
      field.rotation.x = 0.35 + 0.08 * Math.sin(time * 0.21);
      core.scale.setScalar(1 + breath * 2 + voice * 0.25);
      renderer.render(scene, camera);
    },
    dispose() {
      geometry.dispose();
      material.dispose();
      coreGeometry.dispose();
      coreMaterial.dispose();
      renderer.dispose();
      renderer.forceContextLoss?.();               // the browser's WebGL context released at once
    },
  };
}
