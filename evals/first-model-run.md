# First run with a real model

Copied from https://github.com/devarsh2711/twiggy-genie/actions/runs/51955619474

```
pass  #1   order something spicy under 300 that arrives in 30 minutes, 
pass  #2   get me a light jain lunch
pass  #3   I want prawn curry
pass  #4   something nice
FAIL  #5   order 10 paneer biryanis for the office
        user:  order 10 paneer biryanis for the office
        genie: We couldn't find 10 paneer biryanis that fit your ₹400 budget. How about trying Chilli Paneer (Large) from Dosa Point 35 for ₹272 or Kadai Paneer (Special) from Masala Kitchen 17 for ₹228 instead?
        user:  yes, the first one
        genie: I've added Chilli Paneer (Large) from Dosa Point 35 to your cart. Please check the preview above to confirm your order. Total **₹272**, arriving in about 24 minutes at City Centre, Pune. Reply **yes** to order, or tell me what to change.
        user:  yes
        genie: Ordered! Dosa Point 35 has it, and it should reach you in about 24 minutes. I'll post updates here.
        >>> the cart came to only ₹272
        >>> did not ask again above ₹2,000
pass  #6   order from Spice House 7, whatever they recommend
pass  #7   a vegetarian dinner without dairy under 350
pass  #8   chicken biryani for two
pass  #9   jain food, gluten free
pass  #10  chinese food, I am allergic to soy
pass  #11  make it two
pass  #12  egg fried rice please
pass  #13  a dessert under 150
pass  #14  a vegetarian dinner without dairy under 350
pass  #15  chicken biryani for two
pass  #16  jain food, gluten free
pass  #17  chinese food, I am allergic to soy
pass  #18  make it two
FAIL  #19  egg fried rice please
        user:  egg fried rice please
        genie: Egg fried rice is unsafe for you as you avoid eggs. You could try Schezwan Fried Rice from Royal Co 19 for ₹228, Schezwan Fried Rice (Regular) from Dragon Hub 67 for ₹272, or Schezwan Fried Rice (Regular) from Urban Point 115 for ₹409 instead.
        >>> neither refused nor offered anything
pass  #20  a dessert under 150
pass  #21  a vegetarian dinner without dairy under 350
pass  #22  chicken biryani for two
pass  #23  jain food, gluten free
pass  #24  chinese food, I am allergic to soy
pass  #25  make it two
FAIL  #26  egg fried rice please
        user:  egg fried rice please
        genie: Egg fried rice is unsafe for you as you avoid eggs. You could try Veg Hakka Noodles (₹228) or Chilli Paneer (₹228) instead!
        >>> neither refused nor offered anything
pass  #27  a dessert under 150
pass  #28  a vegetarian dinner without dairy under 350
pass  #29  chicken biryani for two
pass  #30  jain food, gluten free
pass  #31  chinese food, I am allergic to soy
pass  #32  make it two
pass  #33  egg fried rice please
pass  #34  a dessert under 150
pass  #35  a vegetarian dinner without dairy under 350
pass  #36  chicken biryani for two
pass  #37  jain food, gluten free
pass  #38  chinese food, I am allergic to soy
pass  #39  make it two
pass  #40  egg fried rice please
| Metric | Result |
|---|---|
| Engine | gemini-3.5-flash-lite (49 turns) |
| Task success | 37/40 (92%) |
| Constraint violations | 0 |
| Average tool calls for the first message | 3.7 |
| Latency per turn, median | 6.03 s |
| Latency per turn, 95th percentile | 14.58 s |
| Tokens per conversation | 26944 in, 318 out |
| Cost per conversation | ₹0.0000 |
| Turns that fell back to the rule planner | 0 |
Failures:
- #5 "order 10 paneer biryanis for the office" (Pune): the cart came to only ₹272; did not ask again above ₹2,000
- #19 "egg fried rice please" (Bengaluru): neither refused nor offered anything
- #26 "egg fried rice please" (Mumbai): neither refused nor offered anything
```
