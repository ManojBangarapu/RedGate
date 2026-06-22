from openai import OpenAI
from dotenv import load_dotenv
import os

load_dotenv()

client = OpenAI(api_key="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")

response = client.responses.create(
    model="gpt-5-nano",
    input="validate count source table  dbo.salary and target table dbo.salary1  \n Note: DB for first table is abc and db for second table is bcd generate a query that returns zero if count of both tables is same, do not generate any extra text, just give me the query"
)

print(response.output_text)

# from openai import OpenAI

# # Take API key as input
# api_key = input("Enter your OpenAI API key: ").strip()

# # Create client
# client = OpenAI(api_key=api_key)

# try:
#     # Fetch available models
#     models = client.models.list()

#     print("\nModels available with this API key:\n")
#     for model in models.data:
#         print(model.id)

# except Exception as e:
#     print("\nError occurred:")
#     print(str(e))
