import { useEffect, useState } from "react";
import apiClient from "@/services/apiClient";

// S-15: berkas privat (foto POD) kini WAJIB login — <img src> tak bisa membawa header Authorization,
// jadi berkas diambil lewat apiClient (Bearer) lalu ditampilkan sebagai object URL.
const toApiPath = (u) => String(u || "").replace(/^\/api(?=\/)/, "");

export async function fetchAuthedBlobUrl(url) {
  const r = await apiClient.get(toApiPath(url), { responseType: "blob" });
  return URL.createObjectURL(r.data);
}

export function useAuthedObjectUrl(url) {
  const [objectUrl, setObjectUrl] = useState(null);
  useEffect(() => {
    if (!url) { setObjectUrl(null); return undefined; }
    let alive = true;
    let created = null;
    fetchAuthedBlobUrl(url)
      .then((u) => { created = u; if (alive) setObjectUrl(u); else URL.revokeObjectURL(u); })
      .catch(() => { if (alive) setObjectUrl(null); });
    return () => { alive = false; if (created) URL.revokeObjectURL(created); };
  }, [url]);
  return objectUrl;
}

export async function openAuthed(url) {
  const win = window.open("", "_blank");
  try {
    const u = await fetchAuthedBlobUrl(url);
    if (win) win.location.href = u; else window.open(u, "_blank");
  } catch (e) {
    if (win) win.close();
    throw e;
  }
}
