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
        Bank bank = new Bank();
        bank.open("a", 100);
        bank.open("b", 0);
        bank.transfer("a", "b", 100);
        check("whole balance", bank.get("a").balance(), 0);
        check("received", bank.get("b").balance(), 100);
        try {
            bank.get("a").deposit(0);
            check("zero deposit throws", "no exception", "IllegalArgumentException");
        } catch (IllegalArgumentException error) {
            check("zero deposit", "refused", "refused");
        }
        finish();
    }
}
