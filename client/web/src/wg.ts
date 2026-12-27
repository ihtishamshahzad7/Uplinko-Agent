/** Parses a WireGuard configuration inside the browser. Private and preshared keys are dropped here and never leave the page. */
export type WgMeta = {
  interfaceName: string; address: string; listenPort: number | null; removedSecrets: number;
  peers: { publicKey: string; endpoint: string; allowedIps: string[]; keepalive: number | null }[];
};

export function parseWireguard(text: string, filename = ""): WgMeta {
  const out: WgMeta = { interfaceName: filename.replace(/\.conf$/i, "").slice(0, 15), address: "", listenPort: null, removedSecrets: 0, peers: [] };
  let section = "";
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.replace(/[#;].*$/, "").trim();
    if (!line) continue;
    const head = /^\[(\w+)\]$/.exec(line);
    if (head) {
      section = head[1].toLowerCase();
      if (section === "peer") out.peers.push({ publicKey: "", endpoint: "", allowedIps: [], keepalive: null });
      continue;
    }
    const i = line.indexOf("=");
    if (i < 0) continue;
    const key = line.slice(0, i).trim().toLowerCase(), value = line.slice(i + 1).trim();
    if (key === "privatekey" || key === "presharedkey") { out.removedSecrets++; continue; }
    const peer = out.peers.at(-1);
    if (section === "interface") {
      if (key === "address") out.address = value.split(",")[0].trim();
      if (key === "listenport") out.listenPort = Number(value) || null;
    } else if (section === "peer" && peer) {
      if (key === "publickey") peer.publicKey = value;
      if (key === "endpoint") peer.endpoint = value;
      if (key === "allowedips") peer.allowedIps.push(...value.split(",").map((x) => x.trim()).filter(Boolean));
      if (key === "persistentkeepalive") peer.keepalive = Number(value) || null;
    }
  }
  if (!out.peers.length && !out.address) throw new Error("This does not look like a WireGuard configuration");
  return out;
}
