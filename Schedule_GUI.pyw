    @staticmethod
    def _parse_log_sailings(log_text):
        """Parse sailing lines from log output into records grouped by carrier."""
        carrier = None
        pol = None
        pod = None
        by_carrier = {}
        fixed_line_re = re.compile(
            r"^\s{2,}([A-Z]{3})\s+([A-Z]{3})\s+(\S+)\s*->\s*(\S+)\s+(?:(\S+)\s+)?CY\s+(.{12})\s+SI\s+(.{12})\s+(.{14})\s+(.+)$"
        )
        # Older log format: routing and vessel were separated only by whitespace.
        legacy_line_re = re.compile(
            r"^\s{2,}([A-Z]{3})\s+([A-Z]{3})\s+(\S+)\s*->\s*(\S+)\s+(?:(\S+)\s+)?CY\s+(.*?)\s+SI\s+(.*?)\s+(direct|transshipment|t/s|\S+)\s+(.+)$"
        )
        hdr_re = re.compile(r"^([A-Z]{3})\s*->\s*([A-Z]{3})\b")
        for raw_line in log_text.splitlines():
            s = raw_line.strip()
            if s.startswith("Carrier :"):
                carrier = s.split(":", 1)[1].strip().upper()
                continue
            if s in SCRIPTS:
                carrier = s
                continue
            mh = hdr_re.match(s)
            if mh:
                pol, pod = mh.group(1).upper(), mh.group(2).upper()
                continue
            m = fixed_line_re.match(raw_line)
            if not m:
                m = legacy_line_re.match(raw_line)
            if m and carrier:
                r_pol, r_pod, etd, eta, tt, cy, si, routing, vv = m.groups()
                rec = {
                    "carrier": carrier,
                    "pol": (r_pol or pol or "").upper(),
                    "pod": (r_pod or pod or "").upper(),
                    "etd": etd.strip(),
                    "eta": eta.strip(),
                    "transit": (tt or "").strip(),
                    "cy": cy.strip(),
                    "si": si.strip(),
                    "routing": routing.strip(),
                    "vessel_voyage": vv.strip(),
                }
                by_carrier.setdefault(carrier, []).append(rec)
        return by_carrier
