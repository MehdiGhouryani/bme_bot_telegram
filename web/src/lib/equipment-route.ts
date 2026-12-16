export function equipmentRoute(path: "/assistant" | "/sign-in", id: unknown) {
  return typeof id === "string" && id.trim() && id.length <= 128
    ? `${path}?equipment_id=${encodeURIComponent(id)}` : path;
}
