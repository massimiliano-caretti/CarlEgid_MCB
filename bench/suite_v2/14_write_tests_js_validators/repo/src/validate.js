// Validation of the signup form. Every validator returns a list of error messages ([] = valid).

const EMAIL = /^[^\s@]+@[^\s@]+\.[a-z]{2,}$/i;

export function validateEmail(email) {
  if (typeof email !== "string" || email.trim() === "") return ["email is required"];
  if (email.length > 254) return ["email is too long"];
  return EMAIL.test(email.trim()) ? [] : ["email is not valid"];
}

export function validatePassword(password, { minLength = 8 } = {}) {
  if (typeof password !== "string" || password === "") return ["password is required"];
  const errors = [];
  if (password.length < minLength) errors.push(`password must be at least ${minLength} characters`);
  if (!/[A-Z]/.test(password)) errors.push("password needs an uppercase letter");
  if (!/[0-9]/.test(password)) errors.push("password needs a digit");
  if (/\s/.test(password)) errors.push("password cannot contain spaces");
  return errors;
}

export function validateAge(age) {
  if (!Number.isInteger(age)) return ["age must be a whole number"];
  if (age < 18) return ["you must be at least 18"];
  if (age > 120) return ["age is not realistic"];
  return [];
}

export function validateSignup(form) {
  const errors = {};
  const checks = {
    email: validateEmail(form.email),
    password: validatePassword(form.password),
    age: validateAge(form.age),
  };
  for (const [field, messages] of Object.entries(checks)) {
    if (messages.length) errors[field] = messages;
  }
  if (form.password && form.email && form.password.toLowerCase().includes(form.email.split("@")[0].toLowerCase())) {
    errors.password = [...(errors.password ?? []), "password cannot contain the email name"];
  }
  return { valid: Object.keys(errors).length === 0, errors };
}
