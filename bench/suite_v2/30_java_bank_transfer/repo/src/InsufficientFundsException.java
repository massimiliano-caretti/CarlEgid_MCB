/** A withdrawal larger than the balance. */
public final class InsufficientFundsException extends RuntimeException {
    private final long missing;

    public InsufficientFundsException(String accountId, long missing) {
        super("account " + accountId + " misses " + missing + " cents");
        this.missing = missing;
    }

    /** How many cents were missing. */
    public long missing() {
        return missing;
    }
}
