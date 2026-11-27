from fastapi import FastAPI

app = FastAPI(title="Purchase Orders")


@app.get("/")
async def home() -> dict[str, str]:
    return {"message": "Purchase Orders app is running"}
