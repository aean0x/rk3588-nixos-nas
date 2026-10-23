# Tailscale VPN (native NixOS)
#
# Public DNS for *.${settings.domain} is the Cloudflare tunnel CNAME, so a phone on the
# tailnet using public resolvers never reaches Caddy. Publish a wildcard
# grey-cloud A record at the node's Tailscale IPv4 instead —
# unroutable off-net, Caddy already allows 100.64.0.0/10. Exact records
# (tunnel CNAMEs like archimedes./homeassistant.) keep DNS priority, so the
# wildcard only catches undeclared hosts → tailnet-only reachability.
{
  config,
  lib,
  pkgs,
  settings,
  ...
}:
let
  wildcardHost = "*.${settings.domain}";
  browserHost = "browser.${settings.domain}";
  lanRoute =
    let
      parts = lib.splitString "." settings.network.address;
    in
    "${builtins.elemAt parts 0}.${builtins.elemAt parts 1}.${builtins.elemAt parts 2}.0/${toString settings.network.prefixLength}";
  wakePort = 3197;
  wakeBroadcast =
    let
      parts = lib.splitString "." settings.network.address;
    in
    if settings.network.prefixLength != 24 then
      throw "nix-pc wake expects a /24 LAN"
    else
      "${builtins.elemAt parts 0}.${builtins.elemAt parts 1}.${builtins.elemAt parts 2}.255";
  wakeScript = pkgs.writers.writePython3 "nix-pc-wol" { } ''
    import hashlib
    import hmac
    import os
    import subprocess
    import sys
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


    ROUTE = "/wake/nix-pc"
    LOCK = threading.Lock()
    LAST = {"t": None}


    def need(name):
        value = os.environ.get(name, "")
        if value == "":
            print("missing", name)
            raise SystemExit(1)
        return value


    def token_bytes():
        cred = need("CREDENTIALS_DIRECTORY")
        path = os.path.join(cred, "wol_wake_token")
        with open(path, "rb") as handle:
            raw = handle.read().strip()
        if raw == b"":
            print("wol_token_empty")
            raise SystemExit(1)
        return raw


    TOKEN = token_bytes()
    WOL_BIN = need("WOL_BIN")
    WOL_BROADCAST = need("WOL_BROADCAST")
    WOL_MAC = need("WOL_MAC")
    WOL_BIND = need("WOL_BIND")
    WOL_PORT = int(need("WOL_PORT"))
    WOL_INTERVAL = float(need("WOL_INTERVAL"))


    def allowed(header):
        presented = header.encode("latin-1", "replace")
        expected = b"Bearer " + TOKEN
        left = hashlib.sha256(presented).digest()
        right = hashlib.sha256(expected).digest()
        return hmac.compare_digest(left, right)


    def send_packet():
        result = subprocess.run(
            [WOL_BIN, "-i", WOL_BROADCAST, WOL_MAC],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode != 0:
            print("wake_failed")
            return False
        return True


    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            code = args[1] if len(args) > 1 else "-"
            path = self.path.split("?", 1)[0]
            sys.stderr.write(
                "wol %s %s %s\n" % (self.command, path, code)
            )
            del fmt

        def finish_response(self, code):
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            if code == 429:
                self.send_header(
                    "Retry-After",
                    str(int(WOL_INTERVAL)),
                )
            self.end_headers()

        def do_POST(self):
            if self.path != ROUTE:
                self.finish_response(404)
                return
            header = self.headers.get("Authorization", "")
            if not allowed(header):
                self.finish_response(401)
                return
            now = time.monotonic()
            with LOCK:
                prev = LAST["t"]
                if prev is not None and now - prev < WOL_INTERVAL:
                    self.finish_response(429)
                    return
                if not send_packet():
                    self.finish_response(500)
                    return
                LAST["t"] = time.monotonic()
            self.finish_response(202)


    def miss(self):
        self.finish_response(404)


    for method in (
        "do_GET",
        "do_PUT",
        "do_DELETE",
        "do_PATCH",
        "do_HEAD",
        "do_OPTIONS",
    ):
        setattr(Handler, method, miss)


    def main():
        server = ThreadingHTTPServer((WOL_BIND, WOL_PORT), Handler)
        server.serve_forever()


    if __name__ == "__main__":
        main()
  '';

in
{
  services.tailscale = {
    enable = true;
    authKeyFile = config.sops.secrets.tailscale_authKey.path;
    openFirewall = true;
    extraUpFlags = [
      "--ssh"
      "--accept-routes"
      "--accept-dns"
      "--advertise-routes=${lanRoute}"
    ];
  };

  networking.firewall.interfaces.tailscale0.allowedTCPPorts = [
    80
    443
    8443
  ];

  systemd.services.tailscale-wildcard-dns = {
    description = "Cloudflare grey-cloud A record ${wildcardHost} → Tailscale IPv4";
    after = [
      "tailscaled.service"
      "network-online.target"
    ];
    wants = [ "tailscaled.service" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      Type = "oneshot";
    };
    path = [
      pkgs.curl
      pkgs.jq
      pkgs.tailscale
    ];
    script = ''
      set -euo pipefail
      TOKEN=$(cat ${config.sops.secrets.cloudflare_dns_api_token.path})
      for _ in $(seq 1 30); do
        IP=$(tailscale ip -4 2>/dev/null || true)
        if [ -n "$IP" ]; then
          break
        fi
        sleep 2
      done
      if [ -z "''${IP:-}" ]; then
        echo "tailscale IPv4 not ready" >&2
        exit 1
      fi
      ZONE_JSON=$(curl -sS -H "Authorization: Bearer $TOKEN" \
        "https://api.cloudflare.com/client/v4/zones?name=${settings.domain}")
      ZONE_ID=$(echo "$ZONE_JSON" | jq -r '.result[0].id // empty')
      if [ -z "$ZONE_ID" ]; then
        echo "cloudflare zone not found for ${settings.domain}" >&2
        exit 1
      fi
      RECORDS=$(curl -sS -H "Authorization: Bearer $TOKEN" \
        "https://api.cloudflare.com/client/v4/zones/$ZONE_ID/dns_records?per_page=500")

      # Drop a stale grey A at browser.<domain> (an earlier deploy of the
      # exact-record variant) so the wildcard actually governs that host.
      STALE=$(echo "$RECORDS" | jq -r --arg n "${browserHost}" \
        '.result[] | select(.name==$n and .type=="A" and (.content|startswith("100."))) | .id')
      for id in $STALE; do
        curl -sS -X DELETE -H "Authorization: Bearer $TOKEN" \
          "https://api.cloudflare.com/client/v4/zones/$ZONE_ID/dns_records/$id" \
          | jq -e '.success == true' >/dev/null
      done

      # Wildcard: replace any non-A record (e.g. tunnel CNAME) at *.${settings.domain}.
      WC_OTHER=$(echo "$RECORDS" | jq -r --arg n "${wildcardHost}" \
        '.result[] | select(.name==$n and .type!="A") | .id')
      for id in $WC_OTHER; do
        curl -sS -X DELETE -H "Authorization: Bearer $TOKEN" \
          "https://api.cloudflare.com/client/v4/zones/$ZONE_ID/dns_records/$id" \
          | jq -e '.success == true' >/dev/null
      done

      WC_A=$(echo "$RECORDS" | jq -r --arg n "${wildcardHost}" \
        '.result[] | select(.name==$n and .type=="A") | .id' | head -1)
      BODY=$(jq -n --arg name "${wildcardHost}" --arg ip "$IP" \
        '{type:"A", name:$name, content:$ip, ttl:120, proxied:false}')
      if [ -n "$WC_A" ]; then
        curl -sS -X PUT -H "Authorization: Bearer $TOKEN" \
          -H "Content-Type: application/json" \
          --data "$BODY" \
          "https://api.cloudflare.com/client/v4/zones/$ZONE_ID/dns_records/$WC_A" \
          | jq -e '.success == true' >/dev/null
      else
        curl -sS -X POST -H "Authorization: Bearer $TOKEN" \
          -H "Content-Type: application/json" \
          --data "$BODY" \
          "https://api.cloudflare.com/client/v4/zones/$ZONE_ID/dns_records" \
          | jq -e '.success == true' >/dev/null
      fi
      echo "${wildcardHost} -> $IP (grey cloud)"
    '';
  };

  systemd.timers.tailscale-wildcard-dns = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "2min";
      OnUnitActiveSec = "15min";
    };
  };

  # Loopback wake endpoint. Tailscale serve publishes /wake. No Funnel.
  # The packet goes to the LAN broadcast, so it leaves network.interface.
  systemd.services.nix-pc-wol = {
    description = "Loopback Wake-on-LAN endpoint for nix-pc";
    wantedBy = [ "multi-user.target" ];
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    serviceConfig = {
      Type = "simple";
      DynamicUser = true;
      ExecStart = wakeScript;
      Restart = "on-failure";
      RestartSec = 2;
      LoadCredential = [
        "wol_wake_token:${config.sops.secrets.wol_wake_token.path}"
      ];
      NoNewPrivileges = true;
    };
    environment = {
      WOL_MAC = settings.nixPcWol.mac;
      WOL_BROADCAST = wakeBroadcast;
      WOL_BIN = "${pkgs.wakeonlan}/bin/wakeonlan";
      WOL_BIND = "127.0.0.1";
      WOL_PORT = toString wakePort;
      WOL_INTERVAL = "30";
    };
  };

  # Publish the GBrain issuer and the nix-pc wake path on the tailnet.
  # settings.gbrainPublicUrl is the issuer. No Funnel.
  systemd.services.gbrain-tailscale-serve = {
    description = "Publish GBrain and nix-pc wake on Tailscale HTTPS port 8443";
    after = [
      "tailscaled.service"
      "nix-pc-wol.service"
    ];
    wants = [ "tailscaled.service" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig.Type = "oneshot";
    path = [ pkgs.tailscale ];
    script = ''
      set -euo pipefail
      for _ in $(seq 1 30); do
        if tailscale status >/dev/null 2>&1; then
          break
        fi
        sleep 2
      done
      tailscale serve --bg --yes --https=8443 --set-path=/.well-known http://127.0.0.1:3131/.well-known
      tailscale serve --bg --yes --https=8443 --set-path=/authorize http://127.0.0.1:3131/authorize
      tailscale serve --bg --yes --https=8443 --set-path=/mcp http://127.0.0.1:3131/mcp
      tailscale serve --bg --yes --https=8443 --set-path=/register http://127.0.0.1:3131/register
      tailscale serve --bg --yes --https=8443 --set-path=/token http://127.0.0.1:3131/token
      tailscale serve --bg --yes --https=8443 --set-path=/wake http://127.0.0.1:${toString wakePort}/wake
    '';
  };
}
