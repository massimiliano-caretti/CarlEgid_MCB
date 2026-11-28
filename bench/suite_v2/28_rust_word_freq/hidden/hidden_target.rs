use wordfreq::report::top;
use wordfreq::text::words;

#[test]
fn hidden_words_are_normalized() {
    assert_eq!(words("Hello, world! HELLO again."), vec!["hello", "world", "hello", "again"]);
    assert_eq!(words("don't stop"), vec!["don't", "stop"]);
}

#[test]
fn hidden_counts_and_ties() {
    assert_eq!(top("The cat. the CAT, the end", 2), vec![("the".to_string(), 3), ("cat".to_string(), 2)]);
    assert_eq!(top("b a c a b", 2), vec![("a".to_string(), 2), ("b".to_string(), 2)]);
    assert_eq!(top("z y x", 3), vec![("x".to_string(), 1), ("y".to_string(), 1), ("z".to_string(), 1)]);
}
