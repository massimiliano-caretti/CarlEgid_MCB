import java.util.Arrays;
import java.util.List;

public final class HiddenTarget {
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
        check("touching", Intervals.format(Intervals.merge(Arrays.asList(new int[] {1, 3}, new int[] {3, 5}))), "[1,5]");
        List<int[]> unsorted = Arrays.asList(new int[] {8, 10}, new int[] {1, 3}, new int[] {2, 4});
        check("unsorted", Intervals.format(Intervals.merge(unsorted)), "[1,4] [8,10]");
        check("input untouched", Intervals.format(unsorted), "[8,10] [1,3] [2,4]");
        check("covered unsorted", Intervals.covered(unsorted), 5);
        finish();
    }
}
