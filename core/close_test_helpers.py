def day_review(client, day):
    response = client.get("/api/op/daily-settlement/", {"date": day})
    return {"reviewed_date": day, "review": response.data["review"]}
