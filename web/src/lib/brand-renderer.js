import * as THREE from "three";
import { SVGLoader } from "three/addons/loaders/SVGLoader.js";

export async function renderBrand(host) {
  const response = await fetch("/brand-symbol.svg");
  if (!response.ok) return () => {};
  const svg = new SVGLoader().parse(await response.text());
  const scene = new THREE.Scene();
  const camera = new THREE.OrthographicCamera(-76, 76, 76, -76, 1, 800);
  camera.position.set(0, 0, 250);
  const group = new THREE.Group();
  for (const path of svg.paths) {
    const material = new THREE.MeshStandardMaterial({
      color: path.color, roughness: .35, metalness: .15, side: THREE.DoubleSide,
    });
    for (const shape of SVGLoader.createShapes(path)) {
      const geometry = new THREE.ExtrudeGeometry(shape, {
        depth: 4, bevelEnabled: true, bevelSegments: 2, bevelSize: .65,
        bevelThickness: .65, curveSegments: 12,
      });
      const mesh = new THREE.Mesh(geometry, material);
      mesh.position.set(-83, 77, path.color.r > .5 ? 2 : 0);
      mesh.scale.y = -1;
      group.add(mesh);
    }
  }
  scene.add(group, new THREE.HemisphereLight(0xffffff, 0xb9c4d2, 2.1));
  const light = new THREE.DirectionalLight(0xffffff, 2.6);
  light.position.set(-80, 100, 180);
  scene.add(light);
  group.rotation.set(.1, -.22, 0);
  const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true, powerPreference: "low-power" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  const draw = () => {
    renderer.setSize(host.clientWidth || 144, host.clientHeight || 144, false);
    renderer.render(scene, camera);
  };
  host.appendChild(renderer.domElement);
  draw();
  host.dataset.rendered = "true";
  const resize = new ResizeObserver(draw);
  resize.observe(host);
  return () => {
    resize.disconnect();
    group.traverse((object) => {
      if (object.isMesh) { object.geometry.dispose(); object.material.dispose(); }
    });
    renderer.dispose();
    renderer.domElement.remove();
    delete host.dataset.rendered;
  };
}
