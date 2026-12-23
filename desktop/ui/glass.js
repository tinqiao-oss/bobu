// Dark liquid glass: blurs and bends the picture behind the window inside a rounded
// rectangle, then adds a rim light and a soft shadow. Falls back to plain dark glass
// when no picture is available.
const VERT = `#version 300 es
in vec2 p; void main() { gl_Position = vec4(p, 0., 1.); }`;

const FRAG = `#version 300 es
precision highp float;
uniform sampler2D tex;
uniform vec2 size;      // window, CSS px
uniform vec4 box;       // centre x, centre y, half w, half h
uniform vec4 bounds;    // part of the window that is on the screen
uniform float radius, dpr, live, seen, fade;
out vec4 color;

float sd(vec2 p, vec2 b, float r) {
  vec2 q = abs(p) - b + r;
  return length(max(q, 0.)) + min(max(q.x, q.y), 0.) - r;
}
vec3 blur(vec2 at, float spread, float lod) {
  vec3 sum = vec3(0.); float total = 0.;
  for (int i = 0; i < 24; i++) {
    float f = (float(i) + .5) / 24., a = float(i) * 2.39996;
    float w = exp(-2. * f);
    vec2 uv = clamp(at + sqrt(f) * spread * vec2(cos(a), sin(a)), bounds.xy + 2., bounds.zw - 2.) / size;
    sum += w * textureLod(tex, uv, lod).rgb; total += w;
  }
  return sum / total;
}
void main() {
  vec2 at = vec2(gl_FragCoord.x / dpr, size.y - gl_FragCoord.y / dpr);
  vec2 p = at - box.xy;
  float d = sd(p, box.zw, radius);
  float inside = clamp(.5 - d * dpr, 0., 1.);

  float dropped = sd(p - vec2(0., 12.), box.zw, radius);
  float shadow = .42 / (1. + exp(dropped / 11.)) * (1. - smoothstep(30., 62., dropped));
  shadow += .16 * exp(-max(d, 0.) / 4.);
  shadow *= seen;

  vec3 c = vec3(0.);
  if (inside > 0.) {
    vec2 e = vec2(.75, 0.);
    vec2 n = normalize(vec2(sd(p + e.xy, box.zw, radius) - sd(p - e.xy, box.zw, radius),
                            sd(p + e.yx, box.zw, radius) - sd(p - e.yx, box.zw, radius)) + 1e-5);
    float bezel = min(20., min(box.z, box.w) * .7);
    float t = clamp(1. + d / bezel, 0., 1.);          // 0 in the flat middle, 1 at the rim
    float bend = 1. - sqrt(max(0., 1. - t * t));      // slope of a round lens edge
    vec2 from = at - n * bend * bezel * 1.7;
    vec3 bg = vec3(.16, .17, .24);
    if (live > .5) {
      bg = mix(blur(from, 20., 2.5), blur(from, 3., .5), smoothstep(.45, .95, t));
    }
    float l = dot(bg, vec3(.2126, .7152, .0722));
    vec3 vivid = clamp(mix(vec3(l), bg, 1.7), 0., 1.);
    // Darker over bright content so white text always reads.
    float bright = smoothstep(.05, .75, l);
    float tint = mix(.42, .76, bright) - .22 * smoothstep(.5, 1., t);
    // Over dark content the glass itself has to carry some light, or it turns into a black slab.
    c = mix(vivid, mix(vec3(.2, .21, .29), vec3(.05, .055, .1), bright), tint);
    float up = .5 - p.y / (2. * box.w);
    c += vec3(.05, .055, .075) * up * up * (1. - .6 * bright);
    float facing = dot(n, normalize(vec2(-.55, -.84)));
    float rim = smoothstep(-1.7, -.4, d);
    c += rim * (.12 + .6 * pow(max(facing, 0.), 1.5) + .4 * pow(max(-facing, 0.), 2.2));
    // Light gathered inside the thick edge.
    c += t * t * t * (.05 + .13 * max(facing, 0.) + .1 * max(-facing, 0.));
  }
  float a = inside + shadow * (1. - inside);
  color = vec4(min(c, 1.) * inside, a) * fade;
}`;

const NAMES = ['size', 'box', 'bounds', 'radius', 'dpr', 'live', 'seen', 'fade'];

/** Calls `changed` with whether it can draw, first only if it cannot, then whenever that changes. */
export function createGlass(canvas, changed) {
  const gl = canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false });
  let u = null;
  let live = 0;
  let before = null;

  // Everything on the graphics card. A driver update or reset drops it.
  function build() {
    const prog = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      gl.attachShader(prog, s);
    }
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;
    gl.useProgram(prog);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const p = gl.getAttribLocation(prog, 'p');
    gl.enableVertexAttribArray(p);
    gl.vertexAttribPointer(p, 2, gl.FLOAT, false, 0, 0);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    u = Object.fromEntries(NAMES.map((k) => [k, gl.getUniformLocation(prog, k)]));
  }

  canvas.addEventListener('webglcontextlost', (e) => {
    // Without this the browser never gives it back.
    e.preventDefault();
    [u, live, before] = [null, 0, null];
    changed(false);
  });
  canvas.addEventListener('webglcontextrestored', () => {
    build();
    changed(!!u);
  });
  if (gl) build();
  if (!u) queueMicrotask(() => changed(false));

  return {
    /** Returns true when the picture changed. */
    setBackdrop(buffer) {
      if (!u) return false;
      if (!buffer || buffer.byteLength < 12) {
        const changed = live === 1;
        live = 0;
        return changed;
      }
      const px = new Uint32Array(buffer);
      if (live && before && before.length === px.length && before.every((v, i) => v === px[i])) return false;
      before = px;
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, px[0], px[1], 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(buffer, 8));
      gl.generateMipmap(gl.TEXTURE_2D);
      live = 1;
      return true;
    },
    draw({ w, h, x, y, r, seen }, bounds, fades) {
      if (!u) return;
      const W = innerWidth, H = innerHeight, dpr = devicePixelRatio;
      const cw = Math.round(W * dpr), ch = Math.round(H * dpr);
      if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }
      gl.viewport(0, 0, cw, ch);
      gl.uniform2f(u.size, W, H);
      gl.uniform4f(u.box, W / 2 + x, H / 2 + y, w / 2, h / 2);
      const [l, t, rt, b] = bounds ?? [0, 0, W, H];
      gl.uniform4f(u.bounds, Math.max(l, 0), Math.max(t, 0), Math.min(rt, W), Math.min(b, H));
      const s = Math.min(1, Math.max(0, seen));
      gl.uniform1f(u.seen, s);
      gl.uniform1f(u.fade, fades ? s : 1);
      gl.uniform1f(u.radius, Math.min(r, w / 2, h / 2));
      gl.uniform1f(u.dpr, dpr);
      gl.uniform1f(u.live, live);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
  };
}
