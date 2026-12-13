// CU-1.1 A2: ¿admite el navegador aceleración 3D (WebGL)? Si no, la app usa el plano 2D.
export function hasWebGL() {
  try {
    const c = document.createElement("canvas");
    return !!(window.WebGLRenderingContext && (c.getContext("webgl2") || c.getContext("webgl")));
  } catch {
    return false;
  }
}
