from venomorm.migrations import Migration
from venomorm.schema import id, string, timestamps, rememberToken

class CreateUsersTable(Migration):
    create = 'users'
    columns = {
        'id': id(),
        'name': string(),
        'email': string().unique(),
        'remember_token': rememberToken(),
        'timestamps': timestamps(),
    }
