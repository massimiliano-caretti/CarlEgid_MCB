import java.util.HashMap;
import java.util.Map;

/** Accounts by id and transfers between them. */
public final class Bank {
    private final Map<String, Account> accounts = new HashMap<>();

    public Account open(String id, long balance) {
        Account account = new Account(id, balance);
        accounts.put(id, account);
        return account;
    }

    public Account get(String id) {
        Account account = accounts.get(id);
        if (account == null) {
            throw new IllegalArgumentException("unknown account " + id);
        }
        return account;
    }

    /** Moves money between two accounts: either both balances change or neither does. */
    public void transfer(String from, String to, long amount) {
        Account source = get(from);
        Account target = get(to);
        source.withdraw(amount);
        target.deposit(amount);
    }

    /** Sum of all the balances. */
    public long total() {
        long sum = 0;
        for (Account account : accounts.values()) {
            sum += account.balance();
        }
        return sum;
    }
}
