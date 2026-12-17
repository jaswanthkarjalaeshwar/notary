# 5. A test that only imports the claimed file does not verify a claim

Status: accepted

The irrelevant-tests scenario showed that "any test importing the claimed module" lets an unrelated passing test verify a claim about another function in that module. Relations are now ranked: references the symbol, explicit reference, criterion id, test name matching the criterion. "Imports the file" is recorded but never qualifies for verified, and is not used at all when the claim names a symbol in that file.
