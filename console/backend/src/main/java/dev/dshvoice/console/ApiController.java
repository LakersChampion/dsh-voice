package dev.dshvoice.console;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;

import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** Read-only JSON API for the console. */
@RestController
@RequestMapping("/api")
public class ApiController {

    private static final List<Service> SERVICES = List.of(
            new Service("turn", "智能断句", "http://127.0.0.1:8765"),
            new Service("asr", "语音识别", "http://127.0.0.1:8766"),
            new Service("gateway", "设备网关", "http://127.0.0.1:8780"),
            new Service("cloud", "记忆云", "http://127.0.0.1:8090"));

    private final Store store;
    private final EvolutionService evolution;
    private final ObjectMapper objectMapper;
    private final HttpClient http = HttpClient.newBuilder()
            .connectTimeout(Duration.ofMillis(900))
            .build();
    private volatile String cachedWslGatewayBase = null;
    private volatile long cachedWslAtMs = 0;

    public ApiController(Store store, EvolutionService evolution, ObjectMapper objectMapper) {
        this.store = store;
        this.evolution = evolution;
        this.objectMapper = objectMapper;
    }

    @GetMapping("/audio")
    public Map<String, Object> audio() {
        Path statusFile = store.dataDir().resolve("runtime").resolve("audio-status.json");
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("statusPath", statusFile.toString());
        payload.put("exists", Files.isRegularFile(statusFile));

        Map<String, Object> status = new LinkedHashMap<>();
        if (Files.isRegularFile(statusFile)) {
            try {
                status = objectMapper.readValue(
                        Files.readString(statusFile),
                        new TypeReference<LinkedHashMap<String, Object>>() { });
            } catch (Exception unreadable) {
                payload.put("error", "状态文件读不出来：" + unreadable.getClass().getSimpleName());
            }
        }
        payload.put("status", status);

        long updated = 0;
        Object updatedField = status.get("updatedMs");
        if (updatedField instanceof Number number) {
            updated = number.longValue();
        }
        payload.put("freshMs", updated == 0 ? null : System.currentTimeMillis() - updated);

        Object pidField = status.get("pid");
        Long pid = pidField instanceof Number number ? number.longValue() : null;
        payload.put("processAlive", pid != null
                && ProcessHandle.of(pid).map(ProcessHandle::isAlive).orElse(false));
        payload.put("watchdog", watchdog());

        List<Map<String, Object>> probes = new ArrayList<>();
        for (Service service : SERVICES) {
            if (service.key().equals("gateway") || service.key().equals("asr")) {
                probes.add(probe(service));
            }
        }
        payload.put("services", probes);
        return payload;
    }

    @GetMapping("/overview")
    public Map<String, Object> overview() {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("generatedMs", System.currentTimeMillis());
        payload.put("dataDir", store.dataDir().toString());
        payload.put("services", services());

        Map<String, Object> databases = new LinkedHashMap<>();
        databases.put("presence", database(store.presenceDb()));
        databases.put("identity", database(store.identityDb()));
        databases.put("speakers", database(store.speakerDb()));
        databases.put("endpointing", database(store.endpointingDb()));
        databases.put("memorySync", database(store.syncDb()));
        databases.put("evolution", database(store.brainDir().resolve("evolution-state.sqlite")));
        payload.put("databases", databases);

        Map<String, Object> counts = new LinkedHashMap<>();
        counts.put("speakerProfiles", Db.count(store.speakerDb(), "speaker_profiles"));
        counts.put("speakerObservations", Db.count(store.speakerDb(), "speaker_observations"));
        counts.put("devices", Db.count(store.identityDb(), "devices"));
        counts.put("deviceEvents", Db.count(store.identityDb(), "device_events"));
        counts.put("voiceEvents", Db.count(store.identityDb(), "voice_events"));
        counts.put("bindings", Db.count(store.identityDb(), "speaker_device_bindings"));
        counts.put("transitions", Db.count(store.presenceDb(), "transitions"));
        counts.put("endpointEvents", Db.count(store.endpointingDb(), "endpoint_events"));
        counts.put("evolutionRounds", Db.count(
                store.brainDir().resolve("evolution-state.sqlite"), "backups"));
        payload.put("counts", counts);

        Map<String, Object> settings = new LinkedHashMap<>();
        settings.put("dataDir", store.dataDir().toString());
        settings.put("brainDir", store.brainDir().toString());
        payload.put("settings", settings);
        return payload;
    }

    @GetMapping("/speakers")
    public Map<String, Object> speakers(@RequestParam(defaultValue = "60") int limit) {
        List<Map<String, Object>> profiles = Db.query(
                store.speakerDb(),
                """
                SELECT p.profile_id, p.display_name, p.observations, p.distinct_days,
                       p.first_seen_ms, p.last_seen_ms, p.retention_days, p.expires_at_ms,
                       (SELECT AVG(similarity) FROM speaker_observations o
                         WHERE o.profile_id = p.profile_id) AS avg_similarity
                FROM speaker_profiles p
                ORDER BY p.last_seen_ms DESC
                """);
        List<Map<String, Object>> observations = Db.query(
                store.speakerDb(),
                """
                SELECT profile_id, at_ms, day_key, similarity
                FROM speaker_observations ORDER BY at_ms DESC LIMIT ?
                """,
                Math.max(1, Math.min(500, limit)));
        List<Map<String, Object>> identity = Db.query(
                store.identityDb(),
                """
                SELECT profile_id, display_name, first_seen_ms, last_seen_ms
                FROM voice_profiles ORDER BY last_seen_ms DESC
                """);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("profiles", profiles);
        payload.put("observations", observations);
        payload.put("identityProfiles", identity);
        return payload;
    }

    @GetMapping("/devices")
    public Map<String, Object> devices() {
        List<Map<String, Object>> devices = Db.query(
                store.identityDb(),
                """
                SELECT device_id, kind, label, mac, ip, first_seen_ms, last_seen_ms, metadata_json
                FROM devices ORDER BY last_seen_ms DESC
                """);
        List<Map<String, Object>> events = Db.query(
                store.identityDb(),
                """
                SELECT id, device_id, event_type, at_ms, source, metadata_json
                FROM device_events ORDER BY at_ms DESC LIMIT 200
                """);
        List<Map<String, Object>> allEvents = Db.query(
                store.identityDb(),
                "SELECT device_id, event_type, at_ms FROM device_events ORDER BY at_ms ASC");

        Map<String, Map<String, Object>> online = new LinkedHashMap<>();
        Map<String, Long> openSince = new LinkedHashMap<>();
        long now = System.currentTimeMillis();
        for (Map<String, Object> event : allEvents) {
            String device = String.valueOf(event.get("device_id"));
            long at = number(event.get("at_ms"));
            boolean connected = String.valueOf(event.get("event_type")).equalsIgnoreCase("connected");
            Map<String, Object> entry = online.computeIfAbsent(device, key -> {
                Map<String, Object> created = new LinkedHashMap<>();
                created.put("deviceId", key);
                created.put("sessions", 0);
                created.put("totalMs", 0L);
                created.put("online", false);
                created.put("lastSeenMs", 0L);
                return created;
            });
            if (connected) {
                openSince.put(device, at);
                entry.put("sessions", ((Number) entry.get("sessions")).intValue() + 1);
                entry.put("online", true);
                entry.put("lastSeenMs", at);
            } else if (openSince.containsKey(device)) {
                long since = openSince.remove(device);
                entry.put("totalMs", ((Number) entry.get("totalMs")).longValue() + Math.max(0, at - since));
                entry.put("online", false);
                entry.put("lastSeenMs", at);
            }
        }
        for (Map.Entry<String, Long> entry : openSince.entrySet()) {
            Map<String, Object> summary = online.get(entry.getKey());
            if (summary != null) {
                summary.put("totalMs",
                        ((Number) summary.get("totalMs")).longValue() + Math.max(0, now - entry.getValue()));
            }
        }

        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("devices", devices);
        payload.put("events", events);
        payload.put("online", new ArrayList<>(online.values()));
        return payload;
    }

    @GetMapping("/xiaozhi")
    public Map<String, Object> xiaozhi() {
        Map<String, Object> payload = new LinkedHashMap<>();
        String defaultBase = "http://127.0.0.1:8780";
        payload.put("simulatorUrl", defaultBase + "/xiaozhi/simulator");
        payload.put("otaUrl", defaultBase + "/xiaozhi/ota/");
        payload.put("gatewayUp", false);
        String token = readGatewayToken();
        for (String base : gatewayBases()) {
            try {
                HttpRequest.Builder builder = HttpRequest.newBuilder(URI.create(base + "/v1/xiaozhi/devices"))
                        .timeout(Duration.ofMillis(1200))
                        .GET();
                if (!token.isEmpty()) {
                    builder.header("Authorization", "Bearer " + token);
                }
                HttpResponse<String> resp = http.send(builder.build(), HttpResponse.BodyHandlers.ofString());
                if (resp.statusCode() == 200) {
                    Map<String, Object> live = objectMapper.readValue(
                            resp.body(),
                            new TypeReference<LinkedHashMap<String, Object>>() { });
                    payload.putAll(live);
                    payload.put("gatewayUp", true);
                    payload.put("simulatorUrl", base + "/xiaozhi/simulator");
                    payload.put("otaUrl", base + "/xiaozhi/ota/");
                    return payload;
                }
            } catch (IOException | InterruptedException ignored) {
                if (ignored instanceof InterruptedException) {
                    Thread.currentThread().interrupt();
                    break;
                }
            }
        }
        Path dbPath = store.dataDir().resolve("xiaozhi").resolve("devices.sqlite");
        List<Map<String, Object>> stored = Db.query(
                dbPath,
                """
                SELECT device_id, label, room, board_type, firmware_version, ip, ssid, rssi,
                       approved, activation_code, mcp_version, last_emotion, last_speaker_id,
                       first_seen_ms, last_seen_ms
                FROM xiaozhi_devices ORDER BY last_seen_ms DESC
                """);
        payload.put("online_count", 0);
        payload.put("total_count", stored.size());
        payload.put("devices", stored);
        return payload;
    }

    @GetMapping("/presence")
    public Map<String, Object> presence(@RequestParam(defaultValue = "14") int days) {
        List<Map<String, Object>> transitions = Db.query(
                store.presenceDb(),
                """
                SELECT id, at_ms, kind, source, detail FROM transitions
                ORDER BY at_ms DESC LIMIT 200
                """);
        List<Map<String, Object>> away = Db.query(
                store.presenceDb(),
                """
                SELECT id, started_ms, ended_ms, start_source, end_source FROM away_sessions
                ORDER BY started_ms DESC LIMIT 200
                """);
        List<Map<String, Object>> meta = Db.query(
                store.presenceDb(), "SELECT key, value FROM meta");

        ZoneId zone = ZoneId.systemDefault();
        LocalDate today = LocalDate.now(zone);
        Map<LocalDate, Long> awayMs = new LinkedHashMap<>();
        for (Map<String, Object> session : away) {
            long start = number(session.get("started_ms"));
            long end = session.get("ended_ms") == null
                    ? System.currentTimeMillis()
                    : number(session.get("ended_ms"));
            splitByDay(awayMs, start, end, zone);
        }
        List<Map<String, Object>> daily = new ArrayList<>();
        int window = Math.max(1, Math.min(90, days));
        for (int offset = window - 1; offset >= 0; offset--) {
            LocalDate day = today.minusDays(offset);
            long awayMinutes = Math.round(awayMs.getOrDefault(day, 0L) / 60_000.0);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("date", day.toString());
            row.put("awayMinutes", awayMinutes);
            row.put("homeMinutes", Math.max(0, 24 * 60 - awayMinutes));
            daily.add(row);
        }
        Map<String, Object> state = new LinkedHashMap<>();
        for (Map<String, Object> row : meta) {
            state.put(String.valueOf(row.get("key")), row.get("value"));
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("transitions", transitions);
        payload.put("awaySessions", away);
        payload.put("daily", daily);
        payload.put("state", state);
        return payload;
    }

    @GetMapping("/endpointing")
    public Map<String, Object> endpointing(@RequestParam(defaultValue = "200") int limit) {
        List<Map<String, Object>> events = Db.query(
                store.endpointingDb(),
                """
                SELECT id, ended_at, probability, silence_ms, corrected, transcript
                FROM endpoint_events ORDER BY id DESC LIMIT ?
                """,
                Math.max(1, Math.min(1000, limit)));
        Map<String, Object> profile = Db.first(
                store.endpointingDb(), "SELECT * FROM profile WHERE id = 1");

        double total = 0;
        int corrections = 0;
        List<Double> probabilities = new ArrayList<>();
        List<Double> silences = new ArrayList<>();
        for (Map<String, Object> event : events) {
            total += number(event.get("silence_ms"));
            if (number(event.get("corrected")) > 0) {
                corrections++;
            }
            probabilities.add(decimal(event.get("probability")));
            silences.add(decimal(event.get("silence_ms")));
        }
        probabilities.sort(Double::compare);
        silences.sort(Double::compare);
        Map<String, Object> stats = new LinkedHashMap<>();
        stats.put("samples", events.size());
        stats.put("corrections", corrections);
        stats.put("avgSilenceMs", events.isEmpty() ? null : Math.round(total / events.size()));
        stats.put("medianSilenceMs", percentile(silences, 0.5));
        stats.put("p50Probability", percentile(probabilities, 0.5));
        stats.put("p90Probability", percentile(probabilities, 0.9));

        Map<String, Object> effective = new LinkedHashMap<>();
        double configuredThreshold = 0.55;
        int configuredWait = 3500;
        Pattern thresholdPattern = Pattern.compile("complete_threshold\\s*=\\s*([0-9.]+)");
        Pattern waitPattern = Pattern.compile("max_wait_ms\\s*=\\s*([0-9]+)");
        Path configFile = Path.of("config.toml");
        if (Files.isRegularFile(configFile)) {
            try {
                String text = Files.readString(configFile);
                Matcher threshold = thresholdPattern.matcher(text);
                if (threshold.find()) {
                    configuredThreshold = Double.parseDouble(threshold.group(1));
                }
                Matcher wait = waitPattern.matcher(text);
                if (wait.find()) {
                    configuredWait = Integer.parseInt(wait.group(1));
                }
            } catch (Exception ignored) {
                // Keep the documented defaults.
            }
        }
        double learnedThreshold = profile == null ? 0 : decimal(profile.get("threshold"));
        Number learnedWait = profile == null ? null : (Number) profile.get("max_wait_ms");
        effective.put("threshold", Math.max(configuredThreshold, learnedThreshold));
        effective.put("maxWaitMs", Math.max(configuredWait, learnedWait == null ? 0 : learnedWait.intValue()));
        effective.put("configThreshold", configuredThreshold);
        effective.put("configMaxWaitMs", configuredWait);

        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("events", events);
        payload.put("profile", profile);
        payload.put("effective", effective);
        payload.put("stats", stats);
        return payload;
    }

    @GetMapping("/turns")
    public Map<String, Object> turns(@RequestParam(defaultValue = "40") int limit) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("turns", readTurns(Math.max(1, Math.min(400, limit))));
        return payload;
    }

    @GetMapping("/timeline")
    public Map<String, Object> timeline(
            @RequestParam(defaultValue = "200") int limit,
            @RequestParam(required = false) String kinds) {
        int capped = Math.max(1, Math.min(1000, limit));
        List<Map<String, Object>> events = new ArrayList<>();

        for (Map<String, Object> row : Db.query(
                store.identityDb(),
                """
                SELECT v.profile_id, v.event_type, v.at_ms, v.session_id, v.confidence
                FROM voice_events v ORDER BY v.at_ms DESC LIMIT 200
                """)) {
            events.add(event(
                    number(row.get("at_ms")),
                    "voice",
                    "识别到声纹",
                    String.valueOf(row.get("profile_id")),
                    Map.of(
                            "sessionId", String.valueOf(row.get("session_id")),
                            "confidence", row.get("confidence") == null ? "-" : row.get("confidence"))));
        }
        for (Map<String, Object> row : Db.query(
                store.identityDb(),
                """
                SELECT device_id, event_type, at_ms, source FROM device_events
                ORDER BY at_ms DESC LIMIT 200
                """)) {
            boolean connected = String.valueOf(row.get("event_type")).equalsIgnoreCase("connected");
            events.add(event(
                    number(row.get("at_ms")),
                    connected ? "device_online" : "device_offline",
                    connected ? "设备连上网络" : "设备离开网络",
                    String.valueOf(row.get("device_id")),
                    Map.of("source", String.valueOf(row.get("source")))));
        }
        for (Map<String, Object> row : Db.query(
                store.presenceDb(),
                "SELECT at_ms, kind FROM transitions ORDER BY at_ms DESC LIMIT 200")) {
            boolean arrived = "arrived_home".equals(String.valueOf(row.get("kind")));
            events.add(event(
                    number(row.get("at_ms")),
                    arrived ? "arrived_home" : "left_home",
                    arrived ? "手机到家" : "手机离家",
                    "家庭网络",
                    Map.of()));
        }
        for (Map<String, Object> row : Db.query(
                store.endpointingDb(),
                "SELECT ended_at, probability, silence_ms FROM endpoint_events"
                        + " ORDER BY id DESC LIMIT 120")) {
            events.add(event(
                    (long) (number(row.get("ended_at")) * 1000),
                    "endpoint",
                    "说完一句",
                    "静音 " + number(row.get("silence_ms")) + " ms",
                    Map.of("probability", round(decimal(row.get("probability")), 3))));
        }
        for (Map<String, Object> turn : readTurns(60)) {
            String role = String.valueOf(turn.get("role")).toLowerCase();
            if (!role.equals("you") && !role.equals("assistant")) {
                continue;
            }
            events.add(event(
                    number(turn.get("atMs")),
                    role.equals("you") ? "turn_user" : "turn_assistant",
                    role.equals("you") ? "你说话" : "助手回答",
                    "",
                    Map.of("text", String.valueOf(turn.get("text")))));
        }

        if (kinds != null && !kinds.isBlank()) {
            List<String> allowed = new ArrayList<>();
            for (String kind : kinds.split(",")) {
                if (!kind.isBlank()) {
                    allowed.add(kind.trim());
                }
            }
            if (allowed.contains("voice")) {
                allowed.add("speaker");
            }
            events.removeIf(item -> !allowed.contains(String.valueOf(item.get("kind"))));
        }
        events.sort(Comparator.comparingLong(item -> -number(item.get("atMs"))));
        if (events.size() > capped) {
            events = new ArrayList<>(events.subList(0, capped));
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("events", events);
        return payload;
    }

    @GetMapping("/evolution")
    public Map<String, Object> evolution() {
        return evolution.snapshot();
    }

    @GetMapping(value = "/logs/{name}", produces = MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<Map<String, Object>> logs(
            @PathVariable String name,
            @RequestParam(defaultValue = "200") int lines) {
        if (!store.logNames().contains(name)) {
            return ResponseEntity.status(404).body(Map.of("error", "unknown log", "name", name));
        }
        Path path = store.log(name);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("name", name);
        payload.put("exists", Files.isRegularFile(path));
        if (!Files.isRegularFile(path)) {
            payload.put("lines", List.of());
            return ResponseEntity.ok(payload);
        }
        String text = store.readText(path, 512_000);
        String[] split = text.split("\n", -1);
        int from = Math.max(0, split.length - Math.max(1, Math.min(2000, lines)));
        List<String> tail = new ArrayList<>();
        for (int index = from; index < split.length; index++) {
            tail.add(split[index]);
        }
        payload.put("lines", tail);
        return ResponseEntity.ok(payload);
    }

    @GetMapping("/log-names")
    public Map<String, Object> logNames() {
        return Map.of("names", store.logNames());
    }

    // ---------------------------------------------------------------- helpers

    private Map<String, Object> services() {
        List<CompletableFuture<Map<String, Object>>> futures = new ArrayList<>();
        for (Service service : SERVICES) {
            futures.add(CompletableFuture.supplyAsync(() -> probe(service)));
        }
        List<Map<String, Object>> results = new ArrayList<>();
        for (CompletableFuture<Map<String, Object>> future : futures) {
            results.add(future.join());
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("services", results);
        payload.put("watchdog", watchdog());
        return payload;
    }

    private Map<String, Object> probe(Service service) {
        List<String> candidates = service.key().equals("gateway")
                ? gatewayBases()
                : List.of(service.base());
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("key", service.key());
        row.put("label", service.label());
        row.put("url", service.base());
        Exception lastError = null;
        for (String base : candidates) {
            long started = System.nanoTime();
            try {
                HttpRequest request = HttpRequest.newBuilder(URI.create(base + "/health"))
                        .timeout(Duration.ofMillis(1200))
                        .GET()
                        .build();
                HttpResponse<String> response = http.send(request, HttpResponse.BodyHandlers.ofString());
                if (response.statusCode() == 200) {
                    row.put("url", base);
                    row.put("up", true);
                    row.put("status", response.statusCode());
                    row.put("latencyMs", (System.nanoTime() - started) / 1_000_000);
                    String body = response.body();
                    row.put("detail", body != null && body.length() > 400 ? body.substring(0, 400) : body);
                    return row;
                }
            } catch (Exception failed) {
                lastError = failed;
            }
        }
        row.put("up", false);
        row.put("status", null);
        row.put("latencyMs", null);
        row.put("detail", lastError != null ? lastError.getClass().getSimpleName() : "Unreachable");
        return row;
    }

    private List<String> gatewayBases() {
        List<String> bases = new ArrayList<>();
        bases.add("http://127.0.0.1:8780");
        String wsl = resolveWslGatewayBase();
        if (wsl != null && !bases.contains(wsl)) {
            bases.add(wsl);
        }
        return bases;
    }

    private String resolveWslGatewayBase() {
        long now = System.currentTimeMillis();
        if (cachedWslGatewayBase != null && now - cachedWslAtMs < 60_000) {
            return cachedWslGatewayBase;
        }
        try {
            Process proc = new ProcessBuilder("wsl.exe", "-d", "Ubuntu-24.04", "-e", "hostname", "-I")
                    .redirectErrorStream(true)
                    .start();
            String out = new String(proc.getInputStream().readAllBytes()).trim();
            proc.waitFor();
            for (String part : out.split("\\s+")) {
                if (part.matches("^\\d+\\.\\d+\\.\\d+\\.\\d+$")) {
                    cachedWslGatewayBase = "http://" + part + ":8780";
                    cachedWslAtMs = now;
                    return cachedWslGatewayBase;
                }
            }
        } catch (Exception ignored) {
            // Non-WSL host; ignore.
        }
        cachedWslAtMs = now;
        return cachedWslGatewayBase;
    }

    private String readGatewayToken() {
        Path envFile = store.dataDir().toAbsolutePath().normalize().getParent();
        if (envFile == null) {
            return "";
        }
        Path dotEnv = envFile.resolve(".env");
        if (!Files.isRegularFile(dotEnv)) {
            return "";
        }
        try {
            for (String line : Files.readAllLines(dotEnv)) {
                String trimmed = line.trim();
                if (trimmed.startsWith("DSH_ESP32_TOKEN=")) {
                    return trimmed.substring("DSH_ESP32_TOKEN=".length()).trim();
                }
            }
        } catch (IOException ignored) {
            return "";
        }
        return "";
    }

    private Map<String, Object> watchdog() {
        Path pidFile = store.logsDir().resolve("watchdog.pid");
        Map<String, Object> payload = new LinkedHashMap<>();
        Long pid = null;
        try {
            if (Files.isRegularFile(pidFile)) {
                pid = Long.parseLong(Files.readString(pidFile).trim());
            }
        } catch (IOException | NumberFormatException ignored) {
            pid = null;
        }
        payload.put("pid", pid);
        payload.put("alive", pid != null && ProcessHandle.of(pid).map(ProcessHandle::isAlive).orElse(false));
        return payload;
    }

    private Map<String, Object> database(Path path) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("path", path.toString());
        row.put("exists", Files.isRegularFile(path));
        row.put("readable", Db.readable(path));
        try {
            row.put("bytes", Files.isRegularFile(path) ? Files.size(path) : 0);
        } catch (IOException missing) {
            row.put("bytes", 0);
        }
        return row;
    }

    private Map<String, Object> event(
            long atMs, String kind, String title, String subject, Map<String, Object> detail) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("atMs", atMs);
        row.put("kind", kind);
        row.put("title", title);
        row.put("subject", subject);
        row.put("detail", detail);
        return row;
    }

    private List<Map<String, Object>> readTurns(int limit) {
        Path path = store.log("conversation.log");
        String text = store.readText(path, 400_000);
        List<Map<String, Object>> turns = new ArrayList<>();
        String stamp = null;
        String role = null;
        StringBuilder body = new StringBuilder();
        for (String raw : text.split("\n", -1)) {
            String line = raw.stripTrailing();
            if (line.startsWith("[") && line.endsWith("]") == false && line.contains("] ")) {
                int close = line.indexOf(']');
                String header = line.substring(0, close + 1);
                String rest = line.substring(close + 1).trim();
                if (rest.endsWith(":")) {
                    if (role != null) {
                        turns.add(turn(stamp, role, body.toString()));
                    }
                    stamp = header.substring(1, header.length() - 1);
                    role = rest.substring(0, rest.length() - 1).trim();
                    body.setLength(0);
                    continue;
                }
            }
            if (role != null) {
                body.append(raw).append('\n');
            }
        }
        if (role != null) {
            turns.add(turn(stamp, role, body.toString()));
        }
        if (turns.size() > limit) {
            turns = new ArrayList<>(turns.subList(turns.size() - limit, turns.size()));
        }
        return turns;
    }

    private Map<String, Object> turn(String stamp, String role, String text) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("stamp", stamp);
        row.put("role", role);
        row.put("text", text.strip());
        long at = 0;
        try {
            at = Instant.parse(stamp).toEpochMilli();
        } catch (RuntimeException ignored) {
            at = 0;
        }
        row.put("atMs", at);
        return row;
    }

    private static void splitByDay(Map<LocalDate, Long> target, long startMs, long endMs, ZoneId zone) {
        long cursor = startMs;
        int guard = 0;
        while (cursor < endMs && guard++ < 400) {
            LocalDate day = Instant.ofEpochMilli(cursor).atZone(zone).toLocalDate();
            long dayEnd = day.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli();
            long step = Math.min(dayEnd, endMs);
            target.merge(day, step - cursor, Long::sum);
            cursor = step;
        }
    }

    private static Double percentile(List<? extends Number> values, double ratio) {
        if (values.isEmpty()) {
            return null;
        }
        int index = (int) Math.round(ratio * (values.size() - 1));
        index = Math.max(0, Math.min(values.size() - 1, index));
        return round(values.get(index).doubleValue(), 3);
    }

    private static double round(double value, int digits) {
        double factor = Math.pow(10, digits);
        return Math.round(value * factor) / factor;
    }

    private static long number(Object value) {
        if (value instanceof Number number) {
            return number.longValue();
        }
        if (value == null) {
            return 0;
        }
        try {
            return (long) Double.parseDouble(String.valueOf(value));
        } catch (NumberFormatException ignored) {
            return 0;
        }
    }

    private static double decimal(Object value) {
        if (value instanceof Number number) {
            return number.doubleValue();
        }
        if (value == null) {
            return 0;
        }
        try {
            return Double.parseDouble(String.valueOf(value));
        } catch (NumberFormatException ignored) {
            return 0;
        }
    }

    private record Service(String key, String label, String base) {
    }
}
