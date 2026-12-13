package dev.dshvoice.console;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * Resolves the gateway data directory and every SQLite file inside it.
 *
 * <p>The console never writes: callers open these paths read-only.</p>
 */
@Component
public class Store {

    private final Path dataDir;

    public Store(@Value("${console.data-dir:}") String configured) {
        this.dataDir = resolve(configured);
    }

    private static Path resolve(String configured) {
        if (configured != null && !configured.isBlank()) {
            return Paths.get(configured).toAbsolutePath().normalize();
        }
        String fromEnv = System.getenv("DSH_VOICE_DATA_DIR");
        if (fromEnv != null && !fromEnv.isBlank()) {
            return Paths.get(fromEnv).toAbsolutePath().normalize();
        }
        Path cursor = Paths.get("").toAbsolutePath().normalize();
        for (int depth = 0; depth < 6 && cursor != null; depth++) {
            Path candidate = cursor.resolve("data");
            if (Files.isDirectory(candidate.resolve("speakers"))
                    || Files.isDirectory(candidate.resolve("agent-brain"))) {
                return candidate;
            }
            cursor = cursor.getParent();
        }
        return Paths.get("data").toAbsolutePath().normalize();
    }

    public Path dataDir() {
        return dataDir;
    }

    public Path presenceDb() {
        return dataDir.resolve("presence").resolve("presence.sqlite");
    }

    public Path identityDb() {
        return dataDir.resolve("identity").resolve("identity.sqlite");
    }

    public Path speakerDb() {
        return dataDir.resolve("speakers").resolve("profiles.sqlite");
    }

    public Path endpointingDb() {
        return dataDir.resolve("speech").resolve("profile.sqlite");
    }

    public Path syncDb() {
        return dataDir.resolve("memory-sync").resolve("state.sqlite");
    }

    public Path brainDir() {
        return dataDir.resolve("agent-brain");
    }

    public Path logsDir() {
        return dataDir.resolve("logs");
    }

    public Path log(String name) {
        return logsDir().resolve(name);
    }

    /** All log files the console is willing to read. */
    public List<String> logNames() {
        return List.of(
                "dsh-voice.log",
                "dsh-voice.err.log",
                "dsh-voice.out.log",
                "conversation.log",
                "sensevoice-service.log",
                "pipecat-service.log",
                "watchdog.log");
    }

    public String readText(Path path, int maxBytes) {
        if (!Files.isRegularFile(path)) {
            return "";
        }
        try {
            byte[] bytes = Files.readAllBytes(path);
            int start = Math.max(0, bytes.length - maxBytes);
            return new String(bytes, start, bytes.length - start, StandardCharsets.UTF_8);
        } catch (IOException missing) {
            return "";
        }
    }

    /** Recursively list markdown files under a directory, newest first. */
    public List<Path> markdownFiles(Path root) {
        List<Path> files = new ArrayList<>();
        if (!Files.isDirectory(root)) {
            return files;
        }
        try (var stream = Files.walk(root)) {
            stream.filter(Files::isRegularFile)
                    .filter(path -> path.toString().toLowerCase().endsWith(".md"))
                    .forEach(files::add);
        } catch (IOException ignored) {
            return files;
        }
        files.sort((left, right) -> {
            try {
                return Files.getLastModifiedTime(right).compareTo(Files.getLastModifiedTime(left));
            } catch (IOException missing) {
                return 0;
            }
        });
        return files;
    }
}
