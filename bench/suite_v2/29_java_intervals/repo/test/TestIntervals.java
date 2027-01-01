import java.util.Arrays;
import java.util.List;

public final class TestIntervals {
    private static int failures = 0;

    private static void check(String name, Object actual, Object expected) {
        if (!String.valueOf(actual).equals(String.valueOf(expected))) {
            failures++;
            System.out.println("FAIL " + name + ": expected " + expected + " but got " + actual);
        }
    }

    private static void finish() {
        if (failures > 0) {
            System.out.println(failures + " failed");
            System.exit(1);
        }
        System.out.println("all tests passed");
    }

    public static void main(String[] args) {
        List<int[]> sorted = Arrays.asList(new int[] {1, 4}, new int[] {2, 6}, new int[] {8, 10});
        check("overlap", Intervals.format(Intervals.merge(sorted)), "[1,6] [8,10]");
        check("covered", Intervals.covered(sorted), 7);
        check("empty", Intervals.format(Intervals.merge(Arrays.<int[]>asList())), "");
        finish();
    }
}
