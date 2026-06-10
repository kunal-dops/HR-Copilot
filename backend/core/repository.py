from typing import Generic, Type, TypeVar, List, Optional
from sqlalchemy.orm import Session
from backend.core.base import Base

T = TypeVar("T", bound=Base)

class BaseRepository(Generic[T]):
    def __init__(self, model: Type[T], db: Session):
        self.model = model
        self.db = db

    def get_by_id(self, id: any) -> Optional[T]:
        return self.db.query(self.model).filter(self.model.id == id).first()

    def create(self, obj: T) -> T:
        self.db.add(obj)
        self.db.flush()
        return obj

    def save(self):
        self.db.commit()

    def refresh(self, obj: T):
        self.db.refresh(obj)