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
        Bank bank = new Bank();
        Account alice = bank.open("alice", 1_000);
        try {
            alice.withdraw(1_500);
            check("withdraw too much throws", "no exception", "InsufficientFundsException");
        } catch (InsufficientFundsException error) {
            check("missing", error.missing(), 500);
        }
        check("balance unchanged after a refused withdrawal", alice.balance(), 1_000);
        try {
            bank.transfer("alice", "nobody", 300);
            check("unknown target throws", "no exception", "IllegalArgumentException");
        } catch (IllegalArgumentException error) {
            check("message", error.getMessage().contains("nobody"), true);
        }
        check("source unchanged after a failed transfer", alice.balance(), 1_000);
        bank.open("bob", 0);
        try {
            bank.transfer("alice", "bob", 5_000);
            check("transfer too much throws", "no exception", "InsufficientFundsException");
        } catch (InsufficientFundsException error) {
            check("missing in transfer", error.missing(), 4_000);
        }
        check("total unchanged", bank.total(), 1_000);
        finish();
    }
}
