public final class TestBank {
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
        bank.open("alice", 10_000);
        bank.open("bob", 500);
        bank.transfer("alice", "bob", 2_500);
        check("alice", bank.get("alice").balance(), 7_500);
        check("bob", bank.get("bob").balance(), 3_000);
        check("total", bank.total(), 10_500);
        bank.get("bob").deposit(1);
        check("deposit", bank.get("bob").balance(), 3_001);
        finish();
    }
}
