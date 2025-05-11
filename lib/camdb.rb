require 'fzf'
require 'pry'

class CamDb
  def initialize
    available_manufacturers = Dir.glob('data/*.yml').map { |f| File.basename(f, '.yml') }
    manufacturers = fzf(available_manufacturers, '-m')
    binding.pry
  end
end