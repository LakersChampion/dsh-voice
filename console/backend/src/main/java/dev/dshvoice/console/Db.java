package dev.dshvoice.console;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Read-only SQLite helpers.
 *
 * <p>Every connection is opened with {@code mode=ro} so a bug here can never
 * corrupt the gateway's own state.</p>
 */
public final class Db {

    private Db() {
    }

    private static String url(Path path) {
        String absolute = path.toAbsolutePath().normalize().toString().replace('\\', '/');
        return "jdbc:sqlite:file:" + absolute + "?mode=ro";
    }

    public static boolean readable(Path path) {
        if (!Files.isRegularFile(path)) {
            return false;
        }
        try (Connection ignored = DriverManager.getConnection(url(path))) {
            return true;
        } catch (SQLException failed) {
            return false;
        }
    }

    public static List<Map<String, Object>> query(Path path, String sql, Object... params) {
        List<Map<String, Object>> rows = new ArrayList<>();
        if (!Files.isRegularFile(path)) {
            return rows;
        }
        try (Connection connection = DriverManager.getConnection(url(path));
             PreparedStatement statement = connection.prepareStatement(sql)) {
            for (int index = 0; index < params.length; index++) {
                statement.setObject(index + 1, params[index]);
            }
            try (ResultSet result = statement.executeQuery()) {
                ResultSetMetaData meta = result.getMetaData();
                int columns = meta.getColumnCount();
                while (result.next()) {
                    Map<String, Object> row = new LinkedHashMap<>();
                    for (int column = 1; column <= columns; column++) {
                        row.put(meta.getColumnLabel(column), result.getObject(column));
                    }
                    rows.add(row);
                }
            }
        } catch (SQLException failed) {
            return rows;
        }
        return rows;
    }

    public static long count(Path path, String table) {
        List<Map<String, Object>> rows = query(path, "SELECT COUNT(*) AS n FROM [" + table + "]");
        if (rows.isEmpty()) {
            return 0;
        }
        Object value = rows.get(0).get("n");
        return value instanceof Number number ? number.longValue() : 0;
    }

    public static Map<String, Object> first(Path path, String sql, Object... params) {
        List<Map<String, Object>> rows = query(path, sql, params);
        return rows.isEmpty() ? null : rows.get(0);
    }
}
