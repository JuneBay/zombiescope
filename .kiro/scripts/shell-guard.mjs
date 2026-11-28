// Shell guard for Kiro PreToolUse hooks. Reads the hook event JSON on stdin.
// Usage: node .kiro/scripts/shell-guard.mjs <aws-readonly|auditor>
// Exit 0 = allow. Exit 2 = block (reason on stderr, shown to the agent).
import { readFileSync } from "node:fs";

const mode = process.argv[2];
let command = "";
try {
  const event = JSON.parse(readFileSync(0, "utf8"));
  const input = event.tool_input ?? {};
  command = String(input.command ?? input.cmd ?? "");
} catch {
  console.error("shell-guard: could not parse hook input; blocking to be safe.");
  process.exit(2);
}

const block = (why) => {
  console.error(`BLOCKED by shell-guard (${mode}): ${why}\nCommand: ${command}`);
  process.exit(2);
};

if (mode === "aws-readonly") {
  // Find every `aws` invocation and inspect "aws <service> <operation>".
  const re = /(^|[\s;&|(`"'])aws(?:\.exe)?(?=\s|$)([^;&|\n`]*)/gi;
  const readOnly = /^(describe|list|get|head)([-_]|$)/i;
  let m;
  while ((m = re.exec(command)) !== null) {
    const words = m[2].split(/\s+/).filter((w) => w && !w.startsWith("-"));
    const [service, op] = words;
    if (!service || service === "help") continue;
    if (service === "s3" && op === "ls") continue;
    if (service === "configure" && ["list", "get", "list-profiles"].includes(op)) continue;
    if (!op || !readOnly.test(op)) {
      block(`'aws ${service} ${op ?? ""}' is not a Describe/List/Get call. ZombieScope never changes an AWS account.`);
    }
  }
  process.exit(0);
}

if (mode === "auditor") {
  if (/[;&>`\n\r]|\$\(|<\(/.test(command)) block("command chaining, redirection and substitution are not allowed.");
  const allowed = [
    /^npm --prefix web run test$/,
    /^python -m pytest scanner -q -p no:cacheprovider$/,
    /^python -m pytest scanner( -q)?$/,
    /^(get-content|gc|cat|type|get-childitem|gci|ls|dir|select-string|sls|rg|grep|findstr|test-path|get-item|resolve-path) /i,
    /^git (status|log|diff|show|ls-files)( |$)/i,
    /^(select-object|select|measure-object|sort-object|where-object|out-string|head|tail|sort)( |$)/i,
  ];
  for (const seg of command.split("|").map((s) => s.trim()).filter(Boolean)) {
    if (!allowed.some((r) => r.test(seg))) block(`'${seg}' is not an allowed read-only command or test command.`);
  }
  process.exit(0);
}

console.error(`shell-guard: unknown mode '${mode}'`);
process.exit(2);
