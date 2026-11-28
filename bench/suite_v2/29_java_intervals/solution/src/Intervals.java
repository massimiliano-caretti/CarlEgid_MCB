import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

/** Merging of closed integer intervals [start, end], each an int[]{start, end}. */
public final class Intervals {
    private Intervals() {
    }

    /** Merges overlapping intervals; the result is sorted by start and the input is not modified. */
    public static List<int[]> merge(List<int[]> intervals) {
        List<int[]> sorted = new ArrayList<>(intervals);
        sorted.sort(Comparator.comparingInt(interval -> interval[0]));
        List<int[]> result = new ArrayList<>();
        for (int[] interval : sorted) {
            if (!result.isEmpty() && interval[0] <= result.get(result.size() - 1)[1]) {
                int[] last = result.get(result.size() - 1);
                last[1] = Math.max(last[1], interval[1]);
            } else {
                result.add(new int[] {interval[0], interval[1]});
            }
        }
        return result;
    }

    /** Total length covered by the intervals (overlaps counted once). */
    public static int covered(List<int[]> intervals) {
        int total = 0;
        for (int[] interval : merge(intervals)) {
            total += interval[1] - interval[0];
        }
        return total;
    }

    /** Text form "[1,3] [5,8]". */
    public static String format(List<int[]> intervals) {
        StringBuilder text = new StringBuilder();
        for (int[] interval : intervals) {
            if (text.length() > 0) {
                text.append(' ');
            }
            text.append('[').append(interval[0]).append(',').append(interval[1]).append(']');
        }
        return text.toString();
    }
}
