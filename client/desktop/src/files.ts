/** Checks before a file leaves this computer. The server repeats its own checks. */
export const MAX_DOC = 10 * 1024 * 1024;
export const TEXT = [".txt", ".md", ".log", ".conf", ".cfg", ".rsc", ".ini", ".json", ".yaml", ".yml", ".xml"];
export const SHEETS = [".xlsx", ".csv"];
export const READABLE = [".pdf", ".docx"];
export const PICTURES = [".png", ".jpg", ".jpeg", ".webp", ".vsdx", ".drawio", ".pptx", ".zip"];
export const DOCS = [...TEXT, ...SHEETS, ...READABLE, ...PICTURES];
export const ending = (name: string) => (/\.[^.\\/]+$/.exec(name)?.[0] ?? "").toLowerCase();

const KEY = /^\s*(?:PrivateKey|PresharedKey)\s*=\s*[A-Za-z0-9+/]{43}=/im;
export const hasKey = (text: string) => KEY.test(text) || text.includes("PRIVATE KEY-----") || /\b(?:private|preshared)-key="?[A-Za-z0-9+/]{43}=/i.test(text);
export const isWireguard = (text: string) => /^\s*\[Interface\]\s*$/im.test(text) && /^\s*(?:PrivateKey|Address|ListenPort)\s*=/im.test(text);

/** A reason to refuse the file, or nothing. */
export async function refusal(f: File): Promise<string> {
  if (!DOCS.includes(ending(f.name))) return "This file type is not accepted. Use text, CSV, PDF, Office, image, drawing or ZIP files.";
  if (!f.size) return "The file is empty";
  if (f.size > MAX_DOC) return "The file is larger than 10 MB";
  if (!READABLE.includes(ending(f.name)) && hasKey(await f.text())) return "The file contains a private key, so it was not sent. Remove the key, or store it under Secrets.";
  return "";
}

const LINES: [RegExp, string][] = [
  [/-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)/g, "[removed]"],
  [/^(\s*(?:PrivateKey|PresharedKey)\s*=\s*).*$/gim, "$1[removed]"],
  [/\b((?:[a-z0-9]+-)*(?:password|passphrase|secret|private-key|preshared-key|pre-shared-key|psk|authentication-password|encryption-password|key)=)(?:"(?:[^"\\]|\\.)*"|[^\s"]+)/gi, "$1[removed]"],
  [/^(\s*(?:enable\s+)?(?:secret|password)\s+(?:\d+\s+)?).+$/gim, "$1[removed]"],
  [/^(\s*username\s+\S+.*?\s(?:secret|password)\s+(?:\d+\s+)?).+$/gim, "$1[removed]"],
  [/^(\s*snmp-(?:server|agent)\s+community\s+(?:read\s+|write\s+)?(?:cipher\s+)?)\S+/gim, "$1[removed]"],
  [/^(\s*snmp-(?:server|agent)\s+.*?\b(?:auth|priv)\s+(?:md5|sha\S*|des|aes(?:\s+\d+)?)\s+)\S+/gim, "$1[removed]"],
  [/((?:local-user|super|set authentication)\b.*?\b(?:cipher|irreversible-cipher|simple)\s+)\S+/gi, "$1[removed]"],
];
/** Takes passwords, keys and communities out of a configuration, on this computer, before it is sent. */
export function stripSecrets(text: string): { text: string; removed: number } {
  let removed = 0;
  for (const [re, to] of LINES) text = text.replace(re, (...m) => { removed++; return to.replace("$1", typeof m[1] === "string" ? m[1] : ""); });
  return { text: text.replace(/(\/snmp community[\s\S]*?)(?=^\/|$(?![\s\S]))/gm, (b) => b.replace(/\bname=(?:"[^"]*"|\S+)/g, () => { removed++; return "name=[removed]"; })), removed };
}
