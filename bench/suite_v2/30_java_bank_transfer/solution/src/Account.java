/** A bank account with a balance in cents. */
public final class Account {
    private final String id;
    private long balance;

    public Account(String id, long balance) {
        this.id = id;
        this.balance = balance;
    }

    public String id() {
        return id;
    }

    public long balance() {
        return balance;
    }

    /** Adds money; the amount must be positive. */
    public void deposit(long amount) {
        if (amount <= 0) {
            throw new IllegalArgumentException("amount must be positive");
        }
        balance += amount;
    }

    /** Takes money out; the amount must be positive and not larger than the balance (InsufficientFundsException). */
    public void withdraw(long amount) {
        if (amount <= 0) {
            throw new IllegalArgumentException("amount must be positive");
        }
        if (amount > balance) {
            throw new InsufficientFundsException(id, amount - balance);
        }
        balance -= amount;
    }
}
