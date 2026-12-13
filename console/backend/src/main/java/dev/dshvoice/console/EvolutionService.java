package dev.dshvoice.console;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.springframework.stereotype.Service;

/**
 * Reads the self-evolution trail written by the {@code dsh-agent-brain} plugin:
 * backup rounds, the markdown the model produced, deep-dream output and the
 * per-file changes each round actually applied.
 */
@Service
public class EvolutionService {

    private static final Pattern DATE_IN_PATH = Pattern.compile("(\\d{4}-\\d{2}-\\d{2})");
    private static final int MAX_DIFF_CELLS = 400_000;
    private static final int MAX_HUNK_LINES = 400;

    /** Files the plugin owns; everything else in the tree is ignored. */
    private static final List<String> TRACKED_ROOTS =
            List.of("MEMORY.md", "UNFINISHED.md", "memory", "knowledge", "skills");

    private final Store store;

    public EvolutionService(Store store) {
        this.store = store;
    }

    public Map<String, Object> snapshot() {
        Path brain = store.brainDir();
        Path stateDb = brain.resolve("evolution-state.sqlite");
        List<Map<String, Object>> backups = Db.query(
                stateDb,
                "SELECT id, created_at_ms, summary, files FROM backups ORDER BY created_at_ms DESC");
        List<Map<String, Object>> sessions = Db.query(
                stateDb,
                "SELECT session_id, turns, last_activity_ms, processed_seq FROM sessions"
                        + " ORDER BY last_activity_ms DESC");
        List<Map<String, Object>> state = Db.query(stateDb, "SELECT key, value FROM state");

        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("generatedMs", System.currentTimeMillis());
        payload.put("brainDir", brain.toString());
        payload.put("rounds", buildRounds(brain, backups));
        payload.put("records", markdown(brain.resolve("memory").resolve("evolution")));
        payload.put("dreams", markdown(brain.resolve("memory").resolve("dreams")));
        payload.put("sessions", sessions);
        payload.put("state", state);
        payload.put("memory", describe(brain.resolve("MEMORY.md")));
        payload.put("unfinished", describe(brain.resolve("UNFINISHED.md")));
        payload.put("stats", stats(brain, backups, sessions, state));
        return payload;
    }

    private Map<String, Object> stats(
            Path brain,
            List<Map<String, Object>> backups,
            List<Map<String, Object>> sessions,
            List<Map<String, Object>> state) {
        long latest = 0;
        for (Map<String, Object> backup : backups) {
            Object value = backup.get("created_at_ms");
            if (value instanceof Number number) {
                latest = Math.max(latest, number.longValue());
            }
        }
        long dreams = 0;
        for (Map<String, Object> row : state) {
            if (String.valueOf(row.get("key")).startsWith("deep_dream:")) {
                dreams++;
            }
        }
        long pending = sessions.stream()
                .filter(row -> {
                    Object turns = row.get("turns");
                    return turns instanceof Number number && number.longValue() > 0;
                })
                .count();
        Map<String, Object> stats = new LinkedHashMap<>();
        stats.put("rounds", backups.size());
        stats.put("latestAtMs", latest == 0 ? null : latest);
        stats.put("sessions", sessions.size());
        stats.put("sessionsWithTurns", pending);
        stats.put("dreams", dreams);
        stats.put("backupBytes", directorySize(brain.resolve("backups")));
        stats.put("records", markdownCount(brain.resolve("memory").resolve("evolution")));
        return stats;
    }

    /**
     * One round is the plugin's own backup taken <em>before</em> it wrote.
     *
     * <p>So a round's changes are {@code diff(next older backup -> this backup)},
     * and the newest round is {@code diff(this backup -> live tree)}.</p>
     */
    private List<Map<String, Object>> buildRounds(Path brain, List<Map<String, Object>> backups) {
        List<Map<String, Object>> rounds = new ArrayList<>();
        for (int index = 0; index < backups.size(); index++) {
            Map<String, Object> backup = backups.get(index);
            String id = String.valueOf(backup.get("id"));
            Path roundDir = brain.resolve("backups").resolve(id);
            Path afterRoot = index == 0 ? brain : brain.resolve("backups").resolve(
                    String.valueOf(backups.get(index - 1).get("id")));
            Map<String, Snapshot> before = scan(roundDir);
            Map<String, Snapshot> after = scan(afterRoot);

            List<Map<String, Object>> files = new ArrayList<>();
            int added = 0;
            int modified = 0;
            int removed = 0;
            int linesAdded = 0;
            int linesRemoved = 0;

            Set<String> paths = new LinkedHashSet<>();
            paths.addAll(before.keySet());
            paths.addAll(after.keySet());
            List<String> ordered = new ArrayList<>(paths);
            ordered.sort(Comparator.naturalOrder());

            for (String path : ordered) {
                Snapshot left = before.get(path);
                Snapshot right = after.get(path);
                String status;
                if (left == null) {
                    status = "added";
                    added++;
                } else if (right == null) {
                    status = "removed";
                    removed++;
                } else if (left.text().equals(right.text())) {
                    continue;
                } else {
                    status = "modified";
                    modified++;
                }
                List<String> leftLines = left == null ? List.of() : left.lines();
                List<String> rightLines = right == null ? List.of() : right.lines();
                List<LineDiff.Change> changes = LineDiff.diff(leftLines, rightLines, MAX_DIFF_CELLS);
                int plus = 0;
                int minus = 0;
                for (LineDiff.Change change : changes) {
                    if ("add".equals(change.type())) {
                        plus++;
                    } else if ("del".equals(change.type())) {
                        minus++;
                    }
                }
                linesAdded += plus;
                linesRemoved += minus;

                Map<String, Object> file = new LinkedHashMap<>();
                file.put("path", path);
                file.put("status", status);
                file.put("added", plus);
                file.put("removed", minus);
                file.put("bytes", right == null ? 0 : right.bytes());
                file.put("lines", right == null ? 0 : rightLines.size());
                file.put("preview", preview(changes));
                files.add(file);
            }

            Map<String, Object> changes = new LinkedHashMap<>();
            changes.put("added", added);
            changes.put("modified", modified);
            changes.put("removed", removed);
            changes.put("linesAdded", linesAdded);
            changes.put("linesRemoved", linesRemoved);

            Map<String, Object> round = new LinkedHashMap<>();
            round.put("id", id);
            round.put("atMs", backup.get("created_at_ms"));
            round.put("summary", summarize(backup.get("summary")));
            round.put("files", files);
            round.put("changes", changes);
            rounds.add(round);
        }
        return rounds;
    }

    private String summarize(Object value) {
        if (value == null) {
            return "自动快照";
        }
        String text = String.valueOf(value).trim();
        if (text.isEmpty()) {
            return "自动快照";
        }
        return text.length() > 600 ? text.substring(0, 600) + "…" : text;
    }

    /** Keep the review readable: drop long unchanged runs, keep the edges. */
    private List<Map<String, Object>> preview(List<LineDiff.Change> changes) {
        List<Map<String, Object>> lines = new ArrayList<>();
        int emitted = 0;
        int sameRun = 0;
        for (LineDiff.Change change : changes) {
            if ("same".equals(change.type())) {
                sameRun++;
                if (sameRun > 2) {
                    continue;
                }
            } else {
                sameRun = 0;
            }
            if (emitted >= MAX_HUNK_LINES) {
                Map<String, Object> marker = new LinkedHashMap<>();
                marker.put("type", "skip");
                marker.put("text", "… 其余变更已折叠 …");
                lines.add(marker);
                break;
            }
            Map<String, Object> line = new LinkedHashMap<>();
            line.put("type", change.type());
            line.put("text", change.text());
            line.put("oldLine", change.oldLine());
            line.put("newLine", change.newLine());
            lines.add(line);
            emitted++;
        }
        return lines;
    }

    private List<Map<String, Object>> markdown(Path directory) {
        List<Map<String, Object>> files = new ArrayList<>();
        for (Path path : store.markdownFiles(directory)) {
            Map<String, Object> item = new LinkedHashMap<>();
            String name = path.getFileName().toString().replace(".md", "");
            item.put("name", name);
            item.put("path", path.toString());
            Matcher matcher = DATE_IN_PATH.matcher(name);
            item.put("date", matcher.find() ? matcher.group(1) : null);
            try {
                item.put("modifiedMs", Files.getLastModifiedTime(path).toMillis());
            } catch (IOException missing) {
                item.put("modifiedMs", null);
            }
            item.put("text", store.readText(path, 200_000));
            files.add(item);
        }
        return files;
    }

    private long markdownCount(Path directory) {
        return store.markdownFiles(directory).size();
    }

    private Map<String, Object> describe(Path path) {
        Map<String, Object> info = new LinkedHashMap<>();
        info.put("path", path.toString());
        info.put("exists", Files.isRegularFile(path));
        if (!Files.isRegularFile(path)) {
            return info;
        }
        try {
            info.put("bytes", Files.size(path));
            info.put("modifiedMs", Files.getLastModifiedTime(path).toMillis());
            String text = store.readText(path, 200_000);
            info.put("lines", text.isEmpty() ? 0 : text.split("\n", -1).length);
            info.put("text", text);
        } catch (IOException missing) {
            info.put("bytes", 0);
        }
        return info;
    }

    private Map<String, Snapshot> scan(Path root) {
        Map<String, Snapshot> files = new HashMap<>();
        if (!Files.isDirectory(root)) {
            return files;
        }
        for (String tracked : TRACKED_ROOTS) {
            Path start = root.resolve(tracked);
            if (Files.isRegularFile(start)) {
                put(files, root, start);
            } else if (Files.isDirectory(start)) {
                for (Path path : store.markdownFiles(start)) {
                    put(files, root, path);
                }
            }
        }
        return files;
    }

    private void put(Map<String, Snapshot> files, Path root, Path path) {
        String relative = root.relativize(path).toString().replace('\\', '/');
        try {
            String text = new String(Files.readAllBytes(path), StandardCharsets.UTF_8);
            files.put(relative, new Snapshot(
                    text,
                    List.of(text.split("\n", -1)),
                    Files.size(path)));
        } catch (IOException unreadable) {
            files.put(relative, new Snapshot("", List.of(), 0));
        }
    }

    private long directorySize(Path root) {
        if (!Files.isDirectory(root)) {
            return 0;
        }
        try (var stream = Files.walk(root)) {
            return stream.filter(Files::isRegularFile).mapToLong(path -> {
                try {
                    return Files.size(path);
                } catch (IOException missing) {
                    return 0;
                }
            }).sum();
        } catch (IOException failed) {
            return 0;
        }
    }

    private record Snapshot(String text, List<String> lines, long bytes) {
    }
}
