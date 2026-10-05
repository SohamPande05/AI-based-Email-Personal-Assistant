'''Defines the Pydantic model for validating and structuring email data.'''

from pydantic import BaseModel, Field
from datetime import datetime

class Email(BaseModel):
    id: str = Field(description="Unique identifier for the email")
    sender: str = Field(description="Email sender")
    subject: str = Field(description="Email subject")
    received_at: datetime = Field(description="Date and time received")
    body: str = Field(description="Email body content")
