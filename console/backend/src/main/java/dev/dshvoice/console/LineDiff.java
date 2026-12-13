package dev.dshvoice.console;

import java.util.ArrayList;
import java.util.List;

/** Minimal line diff (longest common subsequence) for markdown snapshots. */
public final class LineDiff {

    public record Change(String type, String text, int oldLine, int newLine) {
    }

    private LineDiff() {
    }

    public static List<Change> diff(List<String> before, List<String> after, int maxCells) {
        int rows = before.size();
        int cols = after.size();
        if ((long) rows * cols > maxCells) {
            return List.of(new Change("skip", "", 0, 0));
        }
        int[][] table = new int[rows + 1][cols + 1];
        for (int i = rows - 1; i >= 0; i--) {
            for (int j = cols - 1; j >= 0; j--) {
                table[i][j] = before.get(i).equals(after.get(j))
                        ? table[i + 1][j + 1] + 1
                        : Math.max(table[i + 1][j], table[i][j + 1]);
            }
        }
        List<Change> changes = new ArrayList<>();
        int i = 0;
        int j = 0;
        while (i < rows && j < cols) {
            if (before.get(i).equals(after.get(j))) {
                changes.add(new Change("same", before.get(i), i + 1, j + 1));
                i++;
                j++;
            } else if (table[i + 1][j] >= table[i][j + 1]) {
                changes.add(new Change("del", before.get(i), i + 1, 0));
                i++;
            } else {
                changes.add(new Change("add", after.get(j), 0, j + 1));
                j++;
            }
        }
        while (i < rows) {
            changes.add(new Change("del", before.get(i), i + 1, 0));
            i++;
        }
        while (j < cols) {
            changes.add(new Change("add", after.get(j), 0, j + 1));
            j++;
        }
        return changes;
    }
}
