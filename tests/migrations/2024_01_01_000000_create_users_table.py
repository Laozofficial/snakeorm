from snakeorm.migrations import Migration
from snakeorm.schema import id, string, timestamps, rememberToken

class CreateUsersTable(Migration):
    create = 'users'
    columns = {
        'id': id(),
        'name': string(),
        'email': string().unique(),
        'remember_token': rememberToken(),
        'timestamps': timestamps(),
    }
