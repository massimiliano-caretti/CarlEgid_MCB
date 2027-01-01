import java.util.Arrays;

public final class HiddenRegression {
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
        check("single", Intervals.format(Intervals.merge(Arrays.asList(new int[] {2, 9}))), "[2,9]");
        check("nested", Intervals.format(Intervals.merge(Arrays.asList(new int[] {1, 10}, new int[] {2, 3}))), "[1,10]");
        check("disjoint", Intervals.format(Intervals.merge(Arrays.asList(new int[] {1, 2}, new int[] {5, 6}))), "[1,2] [5,6]");
        finish();
    }
}
