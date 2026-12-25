# 9. Judge what decides a test, and judge the change instead of the project

Status: accepted

The final check of the review let wrong code reach ready with an unchanged test: the change had rewritten the file with the expected output. Deleting a failing test, emptying a comparison helper outside the test folders and leaving an old compiled module behind had the same effect. At the same time honest projects were held back by weak spots that had been there for years.

Decision:

* A pass counts only when everything the test decides with is from before the change, is named by a criterion of the user, or was vouched for. That covers the test, its helpers and settings, the files it can read and the functions, constants and classes its assertions use.
* A value that the change set, such as a limit or a table, needs more than a criterion that names it. A test that takes the value from the code passes with any value. The test has to hold the expected value itself, or the user checks the value and vouches for its file. A table is compared entry by entry and an object such as `SETTINGS = Settings(limit=24)` attribute by attribute, so a new entry takes nothing away from tests that use the old ones.
* It does not matter how the change set the value. Code can leave the definition alone and alter the table afterwards: in a loop, under another name, in a function or from another file. notary follows what the statements that run when a file is loaded can put where, back to the values. What it cannot tell apart counts as set by the change.
* Every related test from before the change has to have a result. Otherwise the choice of the command would decide what is verified.
* What ran has to be what is under review. A run starts without compiled files and notary compares every repository file it loaded with the reviewed one.
* Tests of the base are compared with those of the change. Deleted and softened tests keep the decision below ready.
* What a project had before the change is its own setup and does not count against the change. The exceptions are things that act on every test of a run and things the changed code can use.
* Every failure in a run is reported, whether or not a claim or criterion mentions the test.

Consequences: a change that rightly updates expected values needs a look by the user, and so does a new limit when the tests only use it by name. The report says which value it is and which line sets it. Following objects has a limit: a file that a build step packed into a few long lines, or a change so large that a million steps are not enough, counts as setting every value it can use. Tests that the change wrote can stay out of the run with the old ones, because they verify nothing anyway. A test that failed before the change and shares code with it leads to not_ready until the command selects other tests or the test is repaired.
