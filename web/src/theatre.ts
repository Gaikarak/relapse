// The live scene: the shop in 3D, orders as light, the agent as a drone, solved incidents as stars.
// Nothing here is decoration on a timer. Every order, failure, check and memory comes from the state passed to update().
import * as THREE from 'three'
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js'
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js'
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js'
import { LineMaterial } from 'three/addons/lines/LineMaterial.js'
import { LineSegments2 } from 'three/addons/lines/LineSegments2.js'
import { LineSegmentsGeometry } from 'three/addons/lines/LineSegmentsGeometry.js'
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js'
import type { Place, SceneState } from './scene-state'

const HUE = { ice: 0x8fd8ff, agent: 0xffb938, memory: 0xb294ff, bad: 0xff4358, well: 0x57f0b5, hull: 0x0d1433, wire: 0x4a63b8 }
const AT: Record<Place, [number, number, number]> = {
  storefront: [-5.4, 0, 1.2], orders: [-0.9, 0, 0], inventory: [2.9, 0, -4], database: [7.2, 0, -4.8], payments: [3.1, 0, 3.6], bank: [7.6, 0, 3.6],
}
const ENTRY = new THREE.Vector3(-13, 1.2, 4.5)
const LINKS: [Place, Place][] = [['storefront', 'orders'], ['orders', 'inventory'], ['inventory', 'database'], ['orders', 'payments'], ['payments', 'bank']]
const POOL = 90, TRAIL = 7
const vec = (p: Place, y = 0.75) => new THREE.Vector3(AT[p][0], y, AT[p][2])
const arc = (a: THREE.Vector3, b: THREE.Vector3, lift = 0.9) =>
  new THREE.QuadraticBezierCurve3(a, a.clone().lerp(b, 0.5).setY(Math.max(a.y, b.y) + lift), b)

function glowTexture() {
  const c = document.createElement('canvas')
  c.width = c.height = 64
  const g = c.getContext('2d')!, r = g.createRadialGradient(32, 32, 0, 32, 32, 32)
  r.addColorStop(0, '#fff'); r.addColorStop(0.25, 'rgba(255,255,255,.7)'); r.addColorStop(1, 'rgba(255,255,255,0)')
  g.fillStyle = r; g.fillRect(0, 0, 64, 64)
  return new THREE.CanvasTexture(c)
}

/** Each place has its own silhouette, so the shop can be read without its labels. */
function shapes(p: Place): [THREE.BufferGeometry, number][] {
  const box = (w: number, h: number, d: number) => new THREE.BoxGeometry(w, h, d), disc = (r: number, h: number, n = 28) => new THREE.CylinderGeometry(r, r, h, n)
  switch (p) {
    case 'storefront': return [[box(0.35, 1.7, 1.5), 0.95], [box(1.5, 0.3, 1.9), 1.95]]
    case 'orders': return [[new THREE.OctahedronGeometry(1.05), 1.3]]
    case 'inventory': return [[box(1.7, 0.42, 1.7), 0.4], [box(1.4, 0.42, 1.4), 1], [box(1.1, 0.42, 1.1), 1.6]]
    case 'payments': return [[disc(0.95, 0.3, 6), 0.4], [disc(0.95, 0.3, 6), 0.95], [disc(0.95, 0.3, 6), 1.5]]
    case 'database': return [[disc(0.8, 0.4), 0.35], [disc(0.8, 0.4), 0.9], [disc(0.8, 0.4), 1.45]]
    case 'bank': return [[box(1.7, 0.18, 1.3), 0.2], [box(0.22, 1.1, 1), 0.85], [new THREE.ConeGeometry(1.15, 0.6, 4), 1.75]]
  }
}

interface Node { group: THREE.Group; wire: LineMaterial; ring: THREE.Mesh<THREE.RingGeometry, THREE.MeshBasicMaterial>; colour: THREE.Color; heat: number }
interface Packet { on: boolean; bad: boolean; t: number; wait: number; speed: number; legs: THREE.Curve<THREE.Vector3>[] }

export class Theatre {
  private renderer: THREE.WebGLRenderer
  private scene = new THREE.Scene()
  private camera = new THREE.PerspectiveCamera(38, 1, 0.1, 120)
  private composer: EffectComposer
  private bloom: UnrealBloomPass
  private clock = new THREE.Timer()
  private frame = 0
  private visible = true
  private glow = glowTexture()
  private nodes = {} as Record<Place, Node>
  private packets: Packet[] = []
  private trail!: THREE.Points
  private floor!: THREE.ShaderMaterial
  private drone = new THREE.Group()
  private droneAt = vec('orders', 4.4)
  private beam!: THREE.Mesh<THREE.ConeGeometry, THREE.MeshBasicMaterial>
  private sweep!: THREE.Mesh<THREE.RingGeometry, THREE.MeshBasicMaterial>
  private sweepAge = 9
  private stars = new Map<string, { sprite: THREE.Sprite; home: THREE.Vector3; age: number; thread: THREE.Line<THREE.BufferGeometry, THREE.LineBasicMaterial> }>()
  private look = new THREE.Vector3(1, 0.6, 0)
  private pointer = new THREE.Vector2()
  private state: SceneState | null = null
  private inset = { right: 0, bottom: 0 }
  private born = -1
  private sharpness = 1.75
  private pace = { frames: 0, time: 0 }
  private watcher: ResizeObserver
  private seen: IntersectionObserver
  private legs: { good: THREE.Curve<THREE.Vector3>[]; bad: THREE.Curve<THREE.Vector3>[] }

  constructor(private canvas: HTMLCanvasElement, private labels: Map<string, HTMLElement>, private calm: boolean) {
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' })
    this.scene.background = new THREE.Color(0x060918) // not setClearColor, which the composer would brighten a second time
    this.scene.fog = new THREE.FogExp2(0x060918, 0.026)
    this.scene.add(new THREE.HemisphereLight(0x9db8ff, 0x0a0f28, 1.6))
    const key = new THREE.DirectionalLight(0xffffff, 1.4)
    key.position.set(-6, 10, 6)
    this.scene.add(key)

    const door = arc(ENTRY, vec('storefront', 1), 0.6)
    const [so, oi, , op, pb] = LINKS.map(([a, b]) => arc(vec(a, 1), vec(b, 1)))
    this.legs = { good: [door, so, oi, arc(vec('inventory', 1), vec('orders', 1), 1.7), op, pb], bad: [door, arc(vec('storefront', 1), new THREE.Vector3(-8.5, -0.4, 5.5), 1.6)] }

    this.buildFloor(); this.buildShop(); this.buildPackets(); this.buildDrone(); this.buildDust()
    this.composer = new EffectComposer(this.renderer)
    this.composer.addPass(new RenderPass(this.scene, this.camera))
    this.bloom = new UnrealBloomPass(new THREE.Vector2(1, 1), 0.9, 0.6, 0.12)
    this.composer.addPass(this.bloom)
    this.composer.addPass(new OutputPass())

    this.watcher = new ResizeObserver(() => this.resize())
    this.watcher.observe(canvas)
    this.seen = new IntersectionObserver(([e]) => { this.visible = e.isIntersecting })
    this.seen.observe(canvas)
    addEventListener('pointermove', this.point)
    this.resize()
    this.frame = requestAnimationFrame(this.tick)
  }

  private point = (e: PointerEvent) => { if (e.pointerType === 'mouse') this.pointer.set((e.clientX / innerWidth) * 2 - 1, (e.clientY / innerHeight) * 2 - 1) }

  private buildFloor() {
    const nx = 150, nz = 96, at = new Float32Array(nx * nz * 3)
    for (let i = 0; i < nx * nz; i++) at.set([((i % nx) - nx / 2) * 0.34, 0, (Math.floor(i / nx) - nz / 2) * 0.34], i * 3)
    const g = new THREE.BufferGeometry().setAttribute('position', new THREE.BufferAttribute(at, 3))
    this.floor = new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      uniforms: { uTime: { value: 0 }, uShock: { value: 99 }, uShockHue: { value: new THREE.Color(HUE.bad) }, uUnease: { value: 0 }, uScale: { value: 1 } },
      vertexShader: `uniform float uTime, uShock, uUnease, uScale; varying float vWave; varying float vFade;
        void main() { vec3 p = position; float d = length(p.xz - vec2(-0.5, 0.5));
          float front = uShock * 11.0; vWave = exp(-pow((d - front) * 0.55, 2.0)) * exp(-uShock * 0.75);
          p.y += vWave * 1.5 + sin(p.x * 0.5 + uTime * 0.7) * cos(p.z * 0.45 + uTime * 0.5) * (0.07 + uUnease * 0.16) - 0.12;
          vFade = smoothstep(25.0, 5.0, d); vec4 m = modelViewMatrix * vec4(p, 1.0);
          gl_PointSize = uScale * (34.0 + vWave * 60.0) / -m.z; gl_Position = projectionMatrix * m; }`,
      fragmentShader: `uniform vec3 uShockHue; uniform float uUnease; varying float vWave; varying float vFade;
        void main() { float r = length(gl_PointCoord - 0.5); if (r > 0.5) discard;
          vec3 c = mix(mix(vec3(0.12, 0.24, 0.75), vec3(0.5, 0.12, 0.24), uUnease * 0.7), uShockHue, clamp(vWave * 1.6, 0.0, 1.0));
          gl_FragColor = vec4(c, (0.7 + vWave) * vFade * smoothstep(0.5, 0.2, r)); }`,
    })
    this.scene.add(new THREE.Points(g, this.floor))
  }

  private buildShop() {
    for (const p of Object.keys(AT) as Place[]) {
      const group = new THREE.Group(), outside = p === 'database' || p === 'bank'
      const hull = new THREE.MeshStandardMaterial({ color: HUE.hull, roughness: 0.35, metalness: 0.6, emissive: 0x16246a, emissiveIntensity: 0.55 })
      const wire = new LineMaterial({ color: HUE.ice, transparent: true, linewidth: 2.1 })
      for (const [geometry, y] of shapes(p)) {
        const mesh = new THREE.Mesh(geometry, hull), edges = new LineSegments2(new LineSegmentsGeometry().fromEdgesGeometry(new THREE.EdgesGeometry(geometry, 20)), wire)
        mesh.position.y = edges.position.y = y
        if (p === 'bank' && geometry instanceof THREE.ConeGeometry) mesh.rotation.y = edges.rotation.y = Math.PI / 4
        group.add(mesh, edges)
      }
      const ring = new THREE.Mesh(new THREE.RingGeometry(1.5, 1.58, 64), new THREE.MeshBasicMaterial({ color: HUE.wire, transparent: true, side: THREE.DoubleSide, depthWrite: false }))
      ring.rotation.x = -Math.PI / 2
      group.add(ring)
      group.position.set(AT[p][0], 0, AT[p][2])
      if (outside) group.scale.setScalar(0.8)
      this.scene.add(group)
      this.nodes[p] = { group, wire, ring, colour: new THREE.Color(HUE.ice), heat: 0 }
    }
    for (const [a, b] of LINKS) {
      const g = new THREE.BufferGeometry().setFromPoints(arc(vec(a, 1), vec(b, 1)).getPoints(40))
      this.scene.add(new THREE.Line(g, new THREE.LineBasicMaterial({ color: 0x6d8cff, transparent: true, opacity: 0.75 })))
    }
  }

  private buildPackets() {
    for (let i = 0; i < POOL; i++) this.packets.push({ on: false, bad: false, t: 0, wait: 0, speed: 1, legs: [] })
    const g = new THREE.BufferGeometry()
    for (const name of ['position', 'color']) g.setAttribute(name, new THREE.BufferAttribute(new Float32Array(POOL * TRAIL * 3), 3).setUsage(THREE.DynamicDrawUsage))
    this.trail = new THREE.Points(g, new THREE.PointsMaterial({ size: 0.62, map: this.glow, vertexColors: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }))
    this.trail.frustumCulled = false
    this.scene.add(this.trail)
  }

  private buildDrone() {
    const body = new THREE.OctahedronGeometry(0.34), hue = HUE.agent
    const halo = new THREE.Sprite(new THREE.SpriteMaterial({ map: this.glow, color: hue, transparent: true, opacity: 0.32, blending: THREE.AdditiveBlending, depthWrite: false }))
    halo.scale.setScalar(1.6)
    const orbit = new THREE.Mesh(new THREE.TorusGeometry(0.62, 0.018, 6, 48), new THREE.MeshBasicMaterial({ color: hue }))
    orbit.rotation.x = 1.25
    this.drone.add(new THREE.Mesh(body, new THREE.MeshBasicMaterial({ color: 0xc9831a })), halo, orbit)
    const cone = new THREE.ConeGeometry(1.35, 3.4, 40, 1, true).translate(0, -1.7, 0)
    this.beam = new THREE.Mesh(cone, new THREE.MeshBasicMaterial({ color: hue, transparent: true, opacity: 0, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false }))
    this.sweep = new THREE.Mesh(new THREE.RingGeometry(0.94, 1, 72), new THREE.MeshBasicMaterial({ color: hue, transparent: true, opacity: 0, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false }))
    this.sweep.rotation.x = -Math.PI / 2
    this.drone.position.copy(this.droneAt)
    this.scene.add(this.drone, this.beam, this.sweep)
  }

  private buildDust() {
    const at = new Float32Array(420 * 3)
    for (let i = 0; i < 420; i++) at.set([(Math.random() - 0.5) * 60, 3 + Math.random() * 18, -10 - Math.random() * 26], i * 3)
    const g = new THREE.BufferGeometry().setAttribute('position', new THREE.BufferAttribute(at, 3))
    this.scene.add(new THREE.Points(g, new THREE.PointsMaterial({ size: 0.13, map: this.glow, color: 0x7f92d8, transparent: true, opacity: 0.75, depthWrite: false, fog: false })))
  }

  /** Stars fill the open sky right of the headline, in the order they were first learned. */
  private starHome(i: number) {
    const across = (0.35 + i * 0.618) % 1
    return new THREE.Vector3(1.5 + across * 10.5, 3.7 + ((i * 0.38) % 1) * 1.7, -7.5)
  }

  private setStars(names: string[]) {
    for (const [name, s] of this.stars) if (!names.includes(name)) { this.scene.remove(s.sprite, s.thread); s.sprite.material.dispose(); s.thread.geometry.dispose(); this.stars.delete(name) }
    names.forEach((name, i) => {
      if (this.stars.has(name)) return
      const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: this.glow, color: HUE.memory, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, fog: false }))
      const thread = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3()]), new THREE.LineBasicMaterial({ color: HUE.memory, transparent: true, opacity: 0, fog: false }))
      thread.frustumCulled = false
      this.stars.set(name, { sprite, home: this.starHome(i), age: this.state ? 0 : 9, thread })
      this.scene.add(sprite, thread)
    })
  }

  update(next: SceneState) {
    const last = this.state
    this.setStars(next.memories)
    if (last && next.shock && next.shock !== last.shock) {
      this.floor.uniforms.uShock.value = this.calm ? 99 : 0
      this.floor.uniforms.uShockHue.value.set(next.shock.endsWith('recovered') ? HUE.well : HUE.bad)
    }
    if (next.check !== last?.check && next.focus) this.sweepAge = 0
    if (next.second !== last?.second) { this.launch(next.ok, false); this.launch(next.bad, true) }
    this.state = next
  }

  private launch(n: number, bad: boolean) {
    for (let i = 0; i < n; i++) {
      const p = this.packets.find((q) => !q.on)
      if (!p) return
      Object.assign(p, { on: true, bad, t: 0, wait: Math.random(), speed: 1.15 + Math.random() * 0.35, legs: bad ? this.legs.bad : this.legs.good })
    }
  }

  /** Shifts the scene clear of what covers it. A negative bottom means the top is covered instead. */
  setInset(right: number, bottom: number) { this.inset = { right, bottom }; this.resize() }

  private resize() {
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight
    if (!w || !h) return
    const ratio = Math.min(devicePixelRatio, this.sharpness)
    this.renderer.setPixelRatio(ratio); this.renderer.setSize(w, h, false)
    this.composer.setPixelRatio(ratio); this.composer.setSize(w, h)
    this.camera.aspect = w / h
    this.camera.setViewOffset(w, h, this.inset.right / 2, this.inset.bottom / 2, w, h)
    this.camera.updateProjectionMatrix()
    this.floor.uniforms.uScale.value = ratio * (h / 800)
  }

  private tick = (now: number) => {
    this.frame = requestAnimationFrame(this.tick)
    this.clock.update(now)
    if (!this.visible || document.hidden) return
    const dt = Math.min(this.clock.getDelta(), 0.05), t = this.clock.getElapsed(), s = this.state
    if (this.born < 0) this.born = t
    this.keepPace(dt)
    this.moveCamera(t, dt); this.moveShop(t, dt); this.movePackets(dt); this.moveDrone(t, dt); this.moveStars(t, dt)
    const f = this.floor.uniforms
    f.uTime.value = this.calm ? 0 : t
    f.uShock.value += dt
    f.uUnease.value += ((s?.tone === 'ill' ? 1 : 0) - f.uUnease.value) * dt * 1.5
    this.composer.render()
    this.placeLabels()
  }

  /** Trades sharpness for smoothness on slower machines. */
  private keepPace(dt: number) {
    this.pace.frames++; this.pace.time += dt
    if (this.pace.time < 2) return
    if (this.pace.frames / this.pace.time < 45 && this.sharpness > 0.8) { this.sharpness = Math.min(this.sharpness, devicePixelRatio) - 0.25; this.resize() }
    this.pace = { frames: 0, time: 0 }
  }

  private moveCamera(t: number, dt: number) {
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight, focus = this.state?.focus
    // Far enough back that the whole shop, 19 units wide and 10 tall on screen, fits in the part nothing covers
    const reach = Math.max((19 * h) / Math.max(1, w - this.inset.right), (10 * h) / Math.max(1, h - Math.abs(this.inset.bottom))) / (2 * Math.tan(THREE.MathUtils.degToRad(19)))
    ;(this.scene.fog as THREE.FogExp2).density = 0.5 / reach
    const target = new THREE.Vector3(0.9, 1.5, 0)
    if (focus && focus !== 'all') target.lerp(vec(focus, 1), 0.22)
    this.look.lerp(target, 1 - Math.exp(-dt * 1.8))
    const a = this.calm ? 0.1 : 0.1 + Math.sin(t * 0.09) * 0.16 + this.pointer.x * 0.1, up = 0.6 - (this.calm ? 0 : this.pointer.y * 0.05)
    this.camera.position.set(this.look.x + Math.sin(a) * Math.cos(up) * reach, this.look.y + Math.sin(up) * reach, this.look.z + Math.cos(a) * Math.cos(up) * reach)
    this.camera.lookAt(this.look)
  }

  private moveShop(t: number, dt: number) {
    const s = this.state, hue = new THREE.Color()
    let i = 0
    for (const p of Object.keys(AT) as Place[]) {
      const n = this.nodes[p], rise = this.calm ? 1 : THREE.MathUtils.smootherstep(t - this.born - i++ * 0.16, 0, 0.9)
      n.group.scale.setScalar(Math.max(0.001, rise) * (p === 'database' || p === 'bank' ? 0.8 : 1))
      const down = s?.down.includes(p), suspect = s?.suspect === p, cured = s?.cured === p, looking = s?.focus === p
      hue.set(down ? HUE.bad : suspect ? HUE.agent : cured ? HUE.well : HUE.ice)
      n.colour.lerp(hue, 1 - Math.exp(-dt * 6))
      n.heat += ((down || suspect || looking || cured ? 1 : 0) - n.heat) * dt * 6
      n.wire.color.copy(n.colour)
      n.wire.opacity = down && !this.calm ? 0.45 + 0.55 * Math.abs(Math.sin(t * 9 + Math.sin(t * 23))) : 0.55 + n.heat * 0.45
      n.ring.material.color.copy(n.heat > 0.1 ? n.colour : hue.set(HUE.wire))
      n.ring.scale.setScalar(1 + (suspect && !this.calm ? (t * 0.9) % 1 * 0.55 : 0))
      n.ring.material.opacity = suspect && !this.calm ? 1 - ((t * 0.9) % 1) * 0.8 : 0.45 + n.heat * 0.55
      if (p === 'orders' && !this.calm) n.group.children[0].rotation.y = n.group.children[1].rotation.y = t * 0.35
    }
  }

  private movePackets(dt: number) {
    const at = this.trail.geometry.attributes.position as THREE.BufferAttribute, tint = this.trail.geometry.attributes.color as THREE.BufferAttribute
    const good = new THREE.Color(HUE.ice), bad = new THREE.Color(HUE.bad), p3 = new THREE.Vector3()
    this.packets.forEach((p, i) => {
      if (p.on && (p.wait -= dt) <= 0) p.t += dt * p.speed
      if (p.t >= p.legs.length) p.on = false
      for (let k = 0; k < TRAIL; k++) {
        const u = p.t - k * 0.045, shown = p.on && p.wait <= 0 && u >= 0, j = i * TRAIL + k
        if (!shown) { at.setXYZ(j, 0, -50, 0); continue }
        const leg = Math.min(p.legs.length - 1, Math.floor(u))
        p.legs[leg].getPoint(Math.min(1, u - leg), p3)
        at.setXYZ(j, p3.x, p3.y, p3.z)
        const c = p.bad && p.t > 0.85 ? bad : good, fade = (1 - k / TRAIL) ** 1.6 * (p.bad && p.t > 1 ? 2 - p.t : 1)
        tint.setXYZ(j, c.r * fade, c.g * fade, c.b * fade)
      }
    })
    at.needsUpdate = tint.needsUpdate = true
  }

  private moveDrone(t: number, dt: number) {
    const focus = this.state?.focus, on = focus && focus !== 'all' ? focus : null
    const goal = on ? vec(on, 4) : new THREE.Vector3(focus === 'all' ? -0.9 : 2.2, 3.9, -0.6)
    if (!on && !this.calm) goal.add(new THREE.Vector3(Math.sin(t * 0.6) * 1.1, Math.sin(t * 1.1) * 0.18, Math.cos(t * 0.6) * 1.1))
    const before = this.drone.position.clone()
    this.drone.position.lerp(goal, 1 - Math.exp(-dt * 7))
    this.drone.rotation.y += dt * (focus ? 3.2 : 0.8)
    this.drone.rotation.z = THREE.MathUtils.clamp((before.x - this.drone.position.x) * 1.6, -0.5, 0.5)
    const near = on && this.drone.position.distanceTo(goal) < 0.8
    this.beam.position.copy(this.drone.position)
    this.beam.material.opacity += ((near ? 0.11 + (this.calm ? 0 : Math.sin(t * 14) * 0.025) : 0) - this.beam.material.opacity) * dt * 10
    this.sweepAge += dt
    const wide = focus === 'all', life = wide ? 1.1 : 0.7, k = this.sweepAge / life
    this.sweep.position.set(on ? AT[on][0] : 0.8, wide ? 0.15 : 2.6 - k * 2.4, on ? AT[on][2] : 0)
    this.sweep.scale.setScalar(wide ? 1 + k * 10 : 1.5)
    this.sweep.material.opacity = k < 1 && focus && !this.calm ? (1 - k) * 0.9 : 0
  }

  private moveStars(t: number, dt: number) {
    for (const [name, s] of this.stars) {
      s.age += dt
      const k = this.calm ? 1 : THREE.MathUtils.smootherstep(s.age, 0.2, 1.8), lit = this.state?.recalled.includes(name)
      s.sprite.position.lerpVectors(this.drone.position, s.home, k)
      const size = (lit ? 2.1 : 1.05) + (this.calm ? 0 : Math.sin(t * 1.7 + s.home.x) * 0.1) + (1 - k) * 0.8
      s.sprite.scale.setScalar(THREE.MathUtils.lerp(s.sprite.scale.x, size, 0.12))
      s.thread.material.opacity += ((lit ? 0.85 : 0) - s.thread.material.opacity) * dt * 5
      const line = s.thread.geometry.attributes.position as THREE.BufferAttribute, d = this.drone.position
      line.setXYZ(0, s.sprite.position.x, s.sprite.position.y, s.sprite.position.z); line.setXYZ(1, d.x, d.y, d.z)
      line.needsUpdate = true
    }
  }

  private placeLabels() {
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight, p = new THREE.Vector3()
    for (const [key, el] of this.labels) {
      if (key in AT) p.copy(vec(key as Place, -0.35)).add(new THREE.Vector3(0, 0, 1.5))
      else { const star = this.stars.get(key); if (!star) continue; p.copy(star.sprite.position) }
      p.project(this.camera)
      el.style.transform = `translate(${((p.x + 1) / 2) * w}px, ${((1 - p.y) / 2) * h}px) translate(-50%, 0)`
    }
  }

  dispose() {
    cancelAnimationFrame(this.frame)
    removeEventListener('pointermove', this.point)
    this.watcher.disconnect(); this.seen.disconnect()
    this.scene.traverse((o) => {
      const m = o as THREE.Mesh
      m.geometry?.dispose()
      for (const x of m.material ? [m.material].flat() : []) x.dispose()
    })
    this.glow.dispose(); this.bloom.dispose(); this.composer.dispose(); this.renderer.dispose()
  }
}
